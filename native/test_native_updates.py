"""Native update bridge/admission policy: isolated Swift; no app/provider launch."""

from swift_harness import compile_swift
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parent


class NativeUpdatePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='bloom-native-update-tests-')
        cls.addClassCleanup(cls.tmp.cleanup)
        source = (ROOT / 'Updates.swift').read_text()
        policy = source.split(
            '// BEGIN update bridge policy (compiled directly by its regression test).', 1
        )[1].split('// END update bridge policy.', 1)[0]
        runner = pathlib.Path(cls.tmp.name) / 'main.swift'
        runner.write_text(
            'import Foundation\nimport CoreFoundation\nimport Security\n'
            + policy
            + """
let fixtureID="11111111-1111-4111-8111-111111111111"
let leaseID="22222222-2222-4222-8222-222222222222"
func assertTrue(_ value:Bool,_ description:String){if !value{fputs(description+"\\n",stderr);exit(1)}}
/// In memory, so the tests never write a preferences file.
final class MemoryStore:BloomDailyCodeStore {
    var values:[String:Any]=[:]
    func dictionary(forKey key:String)->[String:Any]?{values[key] as? [String:Any]}
    func set(_ value:Any?,forKey key:String){values[key]=value}
    func removeObject(forKey key:String){values[key]=nil}
}
func testDefaults()->MemoryStore{MemoryStore()}
func utc(_ text:String)->Date{ISO8601DateFormatter().date(from:text)!}
let codePattern=try! NSRegularExpression(pattern:"^[0-9a-f]{32}$")
func codeFormat(_ code:String?)->Bool{guard let code=code else{return false};return codePattern.firstMatch(in:code,range:NSRange(code.startIndex...,in:code)) != nil}
final class Sender {
    var requests:[[String:Any]]=[]
    var replies:[(Int,[String:Any]?)->Void]=[]
    func send(_ body:[String:Any],_ reply:@escaping(Int,[String:Any]?)->Void){requests.append(body);replies.append(reply)}
    func reply(_ index:Int,_ status:Int,_ body:[String:Any]?){replies[index](status,body)}
}
let mode=CommandLine.arguments[1]
if mode=="bridge" {
    for action in ["status","check"]{assertTrue(BloomUpdateBridgeCommand(["action":action,"requestId":fixtureID]) != nil,"valid read action")}
    assertTrue(BloomUpdateBridgeCommand(["action":"set-automatic","requestId":fixtureID,"enabled":true])?.enabled == true,"explicit on")
    assertTrue(BloomUpdateBridgeCommand(["action":"set-automatic","requestId":fixtureID,"enabled":false])?.enabled == false,"explicit off")
    assertTrue(BloomUpdateBridgeCommand(["action":"install-now","requestId":fixtureID])?.action == "install-now","Restart to update")
    assertTrue(BloomUpdateBridgeCommand(["action":"install-now","requestId":fixtureID,"enabled":true]) == nil && BloomUpdateBridgeCommand(["action":"install-now"]) == nil,"install-now is strict too")
    for bad:Any in [[:], ["action":"check","requestId":"bad"], ["action":"install","requestId":fixtureID], ["action":"status","requestId":fixtureID,"enabled":true], ["action":"set-automatic","requestId":fixtureID,"enabled":1], ["action":"set-automatic","requestId":fixtureID], ["action":"check","requestId":fixtureID,"url":"https://invalid.test"]] {
        assertTrue(BloomUpdateBridgeCommand(bad)==nil,"reject malformed action")
    }
} else if mode=="origin" {
    let base=URL(string:"http://127.0.0.1:8765/")!
    assertTrue(isBloomUpdateFrame(URL(string:"http://127.0.0.1:8765/?screen=more"),localURL:base,isMainFrame:true,belongsToDashboard:true),"native frame allowed")
    for address in ["http://127.0.0.1:8766/","https://127.0.0.1:8765/","http://localhost:8765/","http://127.0.0.1.evil.test:8765/","http://user:password@127.0.0.1:8765/"] {
        assertTrue(!isBloomUpdateFrame(URL(string:address),localURL:base,isMainFrame:true,belongsToDashboard:true),"reject foreign origin")
    }
    assertTrue(!isBloomUpdateFrame(base,localURL:base,isMainFrame:false,belongsToDashboard:true),"reject subframe")
    assertTrue(!isBloomUpdateFrame(base,localURL:base,isMainFrame:true,belongsToDashboard:false),"reject other webview")
    assertTrue(!isBloomUpdateFrame(base,localURL:nil,isMainFrame:true,belongsToDashboard:true),"reject uninitialized native origin")
} else if mode=="quiet-policy" {
    let P=BloomQuietInstallPolicy.self
    // The first day: exactly as before (away ten minutes, ten minutes after launch, settled).
    assertTrue(P.due(waiting:600,sinceLaunch:3600,userIdle:600),"away ten minutes: install")
    assertTrue(!P.due(waiting:600,sinceLaunch:3600,userIdle:30),"in use, first day: wait")
    assertTrue(!P.due(waiting:86_399,sinceLaunch:3600,userIdle:599),"a second short of a day: still waits for the person")
    assertTrue(!P.due(waiting:60,sinceLaunch:3600,userIdle:9999),"let the download settle")
    assertTrue(!P.due(waiting:9999,sinceLaunch:120,userIdle:9999),"not right after launch")
    assertTrue(!P.due(waiting:.nan,sinceLaunch:3600,userIdle:9999),"non-finite fails closed")
    assertTrue(!P.due(waiting:9999,sinceLaunch:3600,userIdle:.infinity),"non-finite idle fails closed in the first day")
    // After a day: the person's activity no longer holds it (the collector's hard holds still do).
    assertTrue(P.due(waiting:86_400,sinceLaunch:3600,userIdle:30),"after a day, in use is no reason")
    assertTrue(P.due(waiting:86_400*3,sinceLaunch:3600,userIdle:0),"after days, any moment")
    assertTrue(P.due(waiting:86_400,sinceLaunch:3600,userIdle:.nan),"after a day the idle reading doesn't matter")
    assertTrue(!P.due(waiting:86_400*3,sinceLaunch:599,userIdle:9999),"still ten minutes after launch")
    assertTrue(P.automatic(waiting:600) && !P.automatic(waiting:86_400),"soft holds for the first day only")
    assertTrue(P.automatic(waiting:.nan),"unknown wait keeps the soft holds")
    assertTrue(P.sheetBlocks(sheetOpen:true,waiting:86_399) && !P.sheetBlocks(sheetOpen:true,waiting:86_400),"a sheet holds it the first day only")
    assertTrue(!P.sheetBlocks(sheetOpen:false,waiting:60) && P.sheetBlocks(sheetOpen:true,waiting:.nan),"no sheet, no hold; unknown wait keeps it")
    assertTrue(!P.capped(waiting:.nan) && !P.capped(waiting:-5) && P.capped(waiting:.infinity),"only a real day caps it")
} else if mode=="quiet-rule" {
    let P=BloomQuietInstallPolicy.self
    func r(_ busy:Bool,_ sheet:Bool,_ waiting:TimeInterval,_ launch:TimeInterval,_ idle:TimeInterval)->BloomQuietRule{
        P.rule(busy:busy,sheetOpen:sheet,waiting:waiting,sinceLaunch:launch,userIdle:idle)
    }
    assertTrue(r(true,true,60,60,0) == .busy,"an install, quit or probe under way comes first")
    assertTrue(r(false,true,60,60,0) == .sheet && r(false,true,86_400*2,3600,9999) == .sheet,"an open sheet (closed after a day)")
    assertTrue(r(false,false,60,60,0) == .settle && r(false,false,.nan,3600,9999) == .settle,"settling")
    assertTrue(r(false,false,600,120,9999) == .launch && r(false,false,600,.nan,9999) == .launch,"just launched")
    assertTrue(r(false,false,600,3600,30) == .idle,"first day, the Mac in use")
    assertTrue(r(false,false,600,3600,600) == .none && r(false,false,86_400,3600,0) == .none,"nothing holds it")
    for waiting:TimeInterval in [120,600,86_399,86_400,86_400*9] {
        for launch:TimeInterval in [0,599,600,7200] {
            for idle:TimeInterval in [0,30,600,9999] {
                assertTrue(P.due(waiting:waiting,sinceLaunch:launch,userIdle:idle) == (r(false,false,waiting,launch,idle) == .none),"due is the rule without busy or a sheet")
                assertTrue(r(false,false,waiting,launch,idle) != .front,"the front app is never a rule now")
            }
        }
    }
    assertTrue(BloomQuietRule.allCases.map{$0.rawValue} == ["launch","settle","idle","front","sheet","busy","none"],"the collector's list")
} else if mode=="status-after-error" {
    assertTrue(bloomStatusAfterError(domain:"SUSparkleErrorDomain",code:1001,current:"error")=="up-to-date","no new update: up to date")
    assertTrue(bloomStatusAfterError(domain:"SUSparkleErrorDomain",code:1001,current:"up-to-date")=="up-to-date","still up to date")
    assertTrue(bloomStatusAfterError(domain:"SUSparkleErrorDomain",code:2001,current:"up-to-date")=="error","a failed check after up to date is an error, not stale")
    assertTrue(bloomStatusAfterError(domain:NSURLErrorDomain,code:-1009,current:"up-to-date")=="error","offline: error")
    assertTrue(bloomStatusAfterError(domain:"OtherDomain",code:1001,current:"idle")=="error","only Sparkle's own no-update code")
    assertTrue(bloomStatusAfterError(domain:"SUSparkleErrorDomain",code:4007,current:"blocked")=="blocked","the safety check's refusal keeps its words")
    assertTrue(bloomUpdateErrorText(domain:"SUSparkleErrorDomain",code:2001).hasSuffix("(Code 2001)"),"Sparkle's number")
    assertTrue(bloomUpdateErrorText(domain:NSURLErrorDomain,code:-1009).hasSuffix("(Code network -1009)"),"a network code")
    assertTrue(!bloomUpdateErrorText(domain:"x",code:1).contains("Terminal"),"no Terminal")
} else if mode=="post-update-check" {
    let P=BloomQuietInstallPolicy.self
    let now:TimeInterval=1_790_000_000
    assertTrue(P.postUpdateCheck(previousVersion:"1.36.80",currentVersion:"1.36.80",quietRelaunch:true,lastEarlyCheck:nil,now:now),"after a quiet install's relaunch")
    assertTrue(P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:false,lastEarlyCheck:nil,now:now),"a new version, however it was installed")
    assertTrue(!P.postUpdateCheck(previousVersion:"1.36.80",currentVersion:"1.36.80",quietRelaunch:false,lastEarlyCheck:nil,now:now),"an ordinary launch: Sparkle's schedule")
    assertTrue(!P.postUpdateCheck(previousVersion:nil,currentVersion:"1.36.80",quietRelaunch:false,lastEarlyCheck:nil,now:now),"first launch with this rule: nothing to compare")
    assertTrue(!P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:true,lastEarlyCheck:now-3600,now:now),"never twice in six hours: no check, install, relaunch loop")
    assertTrue(P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:true,lastEarlyCheck:now-21_600,now:now),"six hours later, again")
    assertTrue(P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:false,lastEarlyCheck:now+999,now:now),"a saved time in the future is no time")
    assertTrue(P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:false,lastEarlyCheck:.nan,now:now),"nor is a non-finite one")
    assertTrue(!P.postUpdateCheck(previousVersion:"1.36.79",currentVersion:"1.36.80",quietRelaunch:true,lastEarlyCheck:nil,now:.nan),"no clock, no check")
    assertTrue(P.postUpdateCheckDelay>=120 && P.postUpdateCheckDelay<=300,"two to five minutes after launch")
    assertTrue(P.phoneInstall(updateWaiting:true,busy:false) && !P.phoneInstall(updateWaiting:false,busy:false) && !P.phoneInstall(updateWaiting:true,busy:true),"the phone's Install now: only a waiting update, nothing under way")
} else if mode=="quiet-step" {
    let P=BloomQuietInstallPolicy.self
    assertTrue(P.step(automatic:true,updateWaiting:true,busy:false,sheetOpen:false,collectorRunning:true) == .probe,"collector running: its safety check decides")
    assertTrue(P.step(automatic:true,updateWaiting:true,busy:false,sheetOpen:false,collectorRunning:false) == .direct,"collector down: install without its reservation")
    for running in [true,false] {
        assertTrue(P.step(automatic:false,updateWaiting:true,busy:false,sheetOpen:false,collectorRunning:running) == .wait,"Update automatically off: never quietly")
        assertTrue(P.step(automatic:true,updateWaiting:false,busy:false,sheetOpen:false,collectorRunning:running) == .wait,"nothing downloaded: nothing to install")
        assertTrue(P.step(automatic:true,updateWaiting:true,busy:true,sheetOpen:false,collectorRunning:running) == .wait,"an install, quit or probe already under way")
        assertTrue(P.step(automatic:true,updateWaiting:true,busy:false,sheetOpen:true,collectorRunning:running) == .wait,"a sheet is open")
    }
    // The timing rules are the same for both routes (due is checked after step): a direct
    // install still waits for the person to be away, or a day in the background.
    assertTrue(!P.due(waiting:600,sinceLaunch:3600,userIdle:30),"collector down changes no timing")
} else if mode=="restart-offer" {
    let P=BloomQuietInstallPolicy.self
    assertTrue(!P.offerRestart(updateWaiting:true,waiting:3600,collectorRunning:true,busy:false),"the first day: the quiet path's job")
    assertTrue(P.offerRestart(updateWaiting:true,waiting:86_400,collectorRunning:true,busy:false),"waited a day: offer it")
    assertTrue(P.offerRestart(updateWaiting:true,waiting:60,collectorRunning:false,busy:false),"local service down: offer it at once")
    assertTrue(P.offerRestart(updateWaiting:true,waiting:.nan,collectorRunning:false,busy:false),"down, whatever the wait")
    assertTrue(!P.offerRestart(updateWaiting:true,waiting:.nan,collectorRunning:true,busy:false),"an unknown wait is not a day")
    assertTrue(!P.offerRestart(updateWaiting:false,waiting:86_400*3,collectorRunning:false,busy:false),"nothing downloaded: nothing to restart for")
    assertTrue(!P.offerRestart(updateWaiting:true,waiting:86_400*3,collectorRunning:false,busy:true),"not while an install or quit is under way")
    assertTrue(bloomRestartToUpdateTitle=="Restart to Update" && bloomRestartToUpdateNote=="BloomGauge restarts in a few seconds. Darkbloom keeps running.","plain words")
} else if mode=="update-state" {
    let since:TimeInterval=1_790_000_000.75
    let now:TimeInterval=1_790_100_000
    let body=bloomUpdateStateBody(status:"ready-to-install",automatic:true,waitingSince:since,lastRefusal:"model-switch",refusals:12,location:.applications,lastCheck:since-7200.5,blockingRule:.idle,now:now)
    assertTrue(Set(body.keys)==Set(["action","status","automatic","waitingSince","lastRefusal","refusals","location","lastCheck","blockingRule"]),"exact keys")
    assertTrue(body["lastCheck"] as? Int==1_789_992_800 && body["blockingRule"] as? String=="idle","last check in whole seconds, the rule's code")
    let ahead=bloomUpdateStateBody(status:"ready-to-install",automatic:true,waitingSince:now+3600,lastRefusal:nil,refusals:0,location:.applications,lastCheck:now+61,blockingRule:nil,now:now)
    assertTrue(ahead["waitingSince"] is NSNull && ahead["lastCheck"] is NSNull && ahead["blockingRule"] is NSNull,"a clock set back: no future times (the collector refuses them), nothing waiting: no rule")
    assertTrue(bloomUpdateStateBody(status:"idle",automatic:true,waitingSince:nil,lastRefusal:nil,refusals:0,location:.applications,lastCheck:now+60,now:now)["lastCheck"] as? Int==Int(now+60),"a minute of slack")
    assertTrue(body["action"] as? String=="state" && body["waitingSince"] as? Int==1_790_000_000 && body["lastRefusal"] as? String=="model-switch","whole seconds, the code as is")
    assertTrue(body["refusals"] as? Int==12 && body["location"] as? String=="applications" && body["automatic"] as? Bool==true,"counts and location")
    let idle=bloomUpdateStateBody(status:"up-to-date",automatic:false,waitingSince:nil,lastRefusal:nil,refusals:0,location:.diskImage)
    assertTrue(idle["waitingSince"] is NSNull && idle["lastRefusal"] is NSNull && idle["location"] as? String=="disk-image","nothing waiting: nulls")
    assertTrue(idle["lastCheck"] is NSNull && idle["blockingRule"] is NSNull,"never checked, nothing waiting: nulls")
    for bad:TimeInterval in [.nan,.infinity,-5,0,1e12] {
        assertTrue(bloomUpdateStateBody(status:"idle",automatic:true,waitingSince:bad,lastRefusal:nil,refusals:0,location:.elsewhere)["waitingSince"] is NSNull,"an impossible start is no start")
    }
    let odd=bloomUpdateStateBody(status:"idle",automatic:true,waitingSince:nil,lastRefusal:"A model switch at /Users/x",refusals:5_000_000,location:.temporary)
    assertTrue(odd["lastRefusal"] as? String=="other" && odd["refusals"] as? Int==bloomQuietRefusalLimit,"unknown reason and huge counts stay bounded")
    let longest=bloomUpdateStateBody(status:"update-available",automatic:false,waitingSince:99_999_999_999,lastRefusal:"reservation-expired",refusals:bloomQuietRefusalLimit,location:.applications,lastCheck:99_999_999_999,blockingRule:.settle,now:99_999_999_999)
    assertTrue(try! JSONSerialization.data(withJSONObject:longest).count<=256,"fits the collector's 256-byte route")
    assertTrue(bloomQuietRefusal(status:409,reply:["reason":"trial"])=="trial" && bloomQuietRefusal(status:0,reply:nil)=="no-answer","refusal mapping")
    assertTrue(bloomQuietRefusal(status:409,reply:nil)=="other" && bloomQuietRefusal(status:400,reply:["reason":"trial"])=="other","only a 409 carries a reason")
} else if mode=="location" {
    let home="/Users/fixture"
    func at(_ path:String,_ readOnly:Bool=false)->BloomAppLocation{bloomAppLocation(path:path,home:home,readOnlyVolume:readOnly)}
    assertTrue(at("/Applications/BloomGauge.app") == .applications && at("/Applications/Utilities/BloomGauge.app") == .applications,"Applications, at any depth")
    assertTrue(at("/Users/fixture/Applications/BloomGauge.app") == .applications && at("/Users/fixture/Applications/../Applications/BloomGauge.app") == .applications,"~/Applications")
    assertTrue(at("/Volumes/BloomGauge/BloomGauge.app",true) == .diskImage,"the disk image")
    assertTrue(at("/private/var/folders/x1/abc/T/AppTranslocation/4F1E/d/BloomGauge.app",true) == .temporary,"a translocated copy, though read-only")
    assertTrue(at("/private/var/folders/x1/abc/T/BloomGauge.app") == .temporary && at("/tmp/BloomGauge.app") == .temporary,"temporary folders")
    assertTrue(at("/Users/fixture/Downloads/BloomGauge.app") == .elsewhere && at("/Users/fixture/Desktop/BloomGauge.app") == .elsewhere,"Downloads or Desktop")
    assertTrue(at("/Volumes/External/Apps/BloomGauge.app") == .elsewhere,"a writable external drive")
    assertTrue(at("/Users/fixture/ApplicationsOld/BloomGauge.app") == .elsewhere && at("/ApplicationsBackup/BloomGauge.app") == .elsewhere,"a look-alike folder")
    assertTrue(at("/Users/other/Applications/BloomGauge.app") == .elsewhere,"another account's Applications")
    assertTrue(bloomAppLocation(path:"/Applications/BloomGauge.app",home:"",readOnlyVolume:false) == .applications && bloomAppLocation(path:"/Applications/BloomGauge.app",home:"/",readOnlyVolume:false) == .applications,"no home")
} else if mode=="location-notice" {
    assertTrue(bloomLocationReason(.applications)==nil && bloomLocationText(.applications)==nil,"nothing to say in Applications")
    for location in [BloomAppLocation.diskImage,.temporary,.elsewhere] {
        let text=bloomLocationText(location) ?? ""
        assertTrue(text.hasPrefix(bloomLocationReason(location)!+"\\n\\n1. In Finder, drag BloomGauge into the Applications folder"),"why, then the steps")
        assertTrue(text.contains("\\n2. Quit BloomGauge. Darkbloom keeps running.\\n3. Open BloomGauge from the Applications folder."),"numbered steps")
        assertTrue(!text.contains("Terminal") && !text.contains("sudo"),"no Terminal")
    }
    assertTrue(bloomLocationReason(.diskImage)!.contains("can’t install updates") && bloomLocationReason(.elsewhere)!.contains("may not install"),"can't where Sparkle refuses, may not elsewhere")
} else if mode=="relaunch-window" {
    let now:TimeInterval=10_000
    assertTrue(bloomRelaunchWindow(bloomQuietRelaunchRecord(windowVisible:true,appActive:true,now:now),now:now+30) == .front,"front stays front")
    assertTrue(bloomRelaunchWindow(bloomQuietRelaunchRecord(windowVisible:true,appActive:false,now:now),now:now+30) == .back,"background stays behind")
    assertTrue(bloomRelaunchWindow(bloomQuietRelaunchRecord(windowVisible:false,appActive:true,now:now),now:now+30) == .hidden,"closed window stays closed")
    assertTrue(bloomRelaunchWindow(bloomQuietRelaunchRecord(windowVisible:false,appActive:false,now:now),now:now+901) == nil,"stale record: ordinary launch")
    assertTrue(bloomRelaunchWindow(bloomQuietRelaunchRecord(windowVisible:false,appActive:false,now:now),now:now-5) == nil,"future record: ordinary launch")
    assertTrue(bloomRelaunchWindow(bloomQuitRelaunchRecord(now:now),now:now+20) == .quit,"quit record right after the relaunch")
    assertTrue(bloomRelaunchWindow(bloomQuitRelaunchRecord(now:now),now:now+85) == .quit,"install and relaunch may take a while")
    assertTrue(bloomRelaunchWindow(bloomQuitRelaunchRecord(now:now),now:now+91) == nil,"a quit record never closes a later, manual launch")
    let back=bloomQuietRelaunchRecord(windowVisible:true,appActive:false,now:now,frontApp:"com.apple.finder")
    assertTrue(bloomRelaunchFrontApp(back) == "com.apple.finder","remember the app in front")
    assertTrue(bloomRelaunchFrontApp(bloomQuietRelaunchRecord(windowVisible:true,appActive:true,now:now,frontApp:"com.apple.finder")) == nil,"no hand-back when BloomGauge was in front")
    assertTrue(bloomRelaunchFrontApp(["frontApp":String(repeating:"a",count:300)]) == nil && bloomRelaunchFrontApp(nil) == nil,"malformed front app ignored")
    for bad:Any? in [nil,"hidden",["at":now],["window":"hidden"],["at":"x","window":"hidden"],["at":now,"window":"sideways"]] {
        assertTrue(bloomRelaunchWindow(bad,now:now) == nil,"malformed record: ordinary launch")
    }
} else if mode=="probe" {
    for (status,body,expect,why) in [(200,["ready":true,"lease":leaseID] as [String:Any],true,nil),(409,["ready":false,"reason":"excursion"],false,"excursion"),(409,["ready":false,"reason":"model-switch","detail":"A model switch is in progress."],false,"model-switch"),(409,["ready":false,"reason":"/Users/private"],false,"other"),(200,["ready":true,"lease":"bad"],false,"other"),(200,["ready":false,"lease":leaseID],false,"other"),(503,["ready":false],false,"other"),(0,[:],false,"no-answer")] as [(Int,[String:Any],Bool,String?)] {
        let sender=Sender();var called=false;var probe:BloomQuietProbe?=nil;var refusal:String?=nil
        bloomProbeQuietInstall(send:sender.send,automatic:true){called=true;probe=$0;refusal=$1}
        assertTrue(sender.requests[0]["action"] as? String == "prepare" && sender.requests[0]["automatic"] as? Bool == true,"automatic probe")
        sender.reply(0,status,status==0 ? nil : body)
        assertTrue(called && (probe != nil)==expect,"probe result")
        assertTrue(refusal==why,"refusal reason: \(refusal ?? "nil") for \(status)")
        assertTrue(sender.requests.count==1,"a granted reservation is kept for the install, never released by the probe")
        if let probe=probe {
            assertTrue(probe.lease==leaseID && probe.requestId==sender.requests[0]["requestId"] as? String,"probe hands over its request and lease")
            bloomReleaseQuietProbe(probe,send:sender.send)
            assertTrue(sender.requests[1]["action"] as? String == "release" && sender.requests[1]["lease"] as? String == leaseID,"explicit release when the install does not go ahead")
        }
    }
    let sender=Sender();bloomProbeQuietInstall(send:sender.send,automatic:false){_,_ in}
    assertTrue(sender.requests[0]["automatic"]==nil,"after a day the probe drops soft holds")
} else if mode=="daily-code-format" {
    var seen=Set<String>()
    for _ in 0..<200 {
        let code=bloomDailyUpdateCode(defaults:testDefaults(),now:utc("2026-10-03T12:00:00Z"))
        assertTrue(codeFormat(code),"32 lowercase hex characters")
        seen.insert(code!)
    }
    assertTrue(seen.count==200,"fresh random code for every new store: never derived from an ID")
    let fixed=bloomDailyUpdateCode(defaults:testDefaults(),now:utc("2026-10-03T12:00:00Z"),random:{n in (0..<n).map{UInt8($0*17)}})
    assertTrue(fixed=="00112233445566778899aabbccddeeff","the code is exactly the 16 random bytes in hex")
    var asked:[Int]=[]
    _=bloomDailyUpdateCode(defaults:testDefaults(),now:utc("2026-10-03T12:00:00Z"),random:{n in asked.append(n);return [UInt8](repeating:0xab,count:n)})
    assertTrue(asked==[16],"16 bytes, asked once")
    assertTrue(bloomSecureRandomBytes(16)?.count==16 && bloomSecureRandomBytes(0)==nil,"system generator")
} else if mode=="daily-code-day" {
    let defaults=testDefaults()
    let central=TimeZone(identifier:"America/Chicago")!
    assertTrue(dailyUpdateCodeTimeZone.identifier=="America/Chicago","US Central day")
    assertTrue(bloomDailyCodeDay(utc("2026-10-03T04:59:59Z"))=="2026-10-02" && bloomDailyCodeDay(utc("2026-10-03T05:00:00Z"))=="2026-10-03","Central midnight is 05:00 UTC in summer")
    assertTrue(bloomDailyCodeDay(utc("2026-11-01T05:30:00Z"))=="2026-11-01" && bloomDailyCodeDay(utc("2026-11-02T05:30:00Z"))=="2026-11-01","DST ends: still the same Central day (a real time zone, not a fixed offset)")
    let first=bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T05:00:00Z"),timeZone:central)!
    for later in ["2026-10-03T12:00:00Z","2026-10-03T23:59:59Z","2026-10-04T04:59:59Z"] {
        assertTrue(bloomDailyUpdateCode(defaults:defaults,now:utc(later),timeZone:central,random:{_ in assertTrue(false,"no new randomness within the day");return nil})==first,"same code within a Central day, across the UTC midnight")
    }
    let next=bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-04T05:00:00Z"),timeZone:central)!
    assertTrue(codeFormat(next) && next != first,"new code after the Central day changes")
    let saved=defaults.dictionary(forKey:dailyUpdateCodeDefaultsKey) ?? [:]
    assertTrue(Set(saved.keys)==Set(["day","code"]) && saved["day"] as? String=="2026-10-04" && saved["code"] as? String==next,"stored as {day, code} only")
    assertTrue(Array(defaults.values.keys)==[dailyUpdateCodeDefaultsKey] && !String(describing:defaults.values).contains(first),"old code not kept anywhere")
    let back=bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T12:00:00Z"),timeZone:central)!
    assertTrue(back != first && back != next,"a clock set back is another day: new code, the old one never returns")
    let utcZone=TimeZone(identifier:"UTC")!
    let other=testDefaults()
    let a=bloomDailyUpdateCode(defaults:other,now:utc("2026-10-03T04:00:00Z"),timeZone:utcZone)!
    assertTrue(bloomDailyUpdateCode(defaults:other,now:utc("2026-10-03T06:00:00Z"),timeZone:utcZone)==a,"injected time zone decides the day")
    for bad:Any in [["day":"2026-10-03","code":"ABCDEF0123456789ABCDEF0123456789"],["day":"2026-10-03","code":"short"],["day":"2026-10-03","code":a,"extra":"x"],"text"] {
        other.set(bad,forKey:dailyUpdateCodeDefaultsKey)
        let fresh=bloomDailyUpdateCode(defaults:other,now:utc("2026-10-03T06:00:00Z"),timeZone:utcZone)
        assertTrue(codeFormat(fresh) && fresh != a,"a malformed saved value is replaced")
    }
} else if mode=="daily-code-random-fails" {
    let defaults=testDefaults()
    assertTrue(bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T12:00:00Z"),random:{_ in nil})==nil,"generator failed: no code")
    assertTrue(defaults.values.isEmpty,"nothing stored")
    assertTrue(bloomUpdateFeedParameters(code:bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T12:00:00Z"),random:{_ in nil})).isEmpty,"nothing sent")
    assertTrue(bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T12:00:00Z"),random:{n in [UInt8](repeating:1,count:n-1)})==nil,"short random read: no code")
    let old=bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-03T12:00:00Z"))!
    assertTrue(bloomDailyUpdateCode(defaults:defaults,now:utc("2026-10-04T12:00:00Z"),random:{_ in nil})==nil,"new day, generator failed: no code (yesterday's is never reused)")
    assertTrue(defaults.values.isEmpty && old.count==32,"yesterday's code removed")
} else if mode=="feed-parameters" {
    let _:BloomDailyCodeStore=UserDefaults.standard  // the app's store satisfies the protocol
    let code=bloomDailyUpdateCode(defaults:testDefaults(),now:utc("2026-10-03T12:00:00Z"))
    let parameters=bloomUpdateFeedParameters(code:code)
    assertTrue(parameters.count==1 && parameters.filter{$0["key"]=="d"}.count==1,"exactly one d entry")
    assertTrue(parameters[0]["value"]==code && codeFormat(parameters[0]["value"]),"its value is the daily code")
    assertTrue(Set(parameters[0].keys)==Set(["key","value","displayKey","displayValue"]),"Sparkle's documented keys")
    assertTrue(!(parameters[0]["displayValue"] ?? "").contains(code!),"the code itself is never offered for display")
    assertTrue(bloomUpdateFeedParameters(code:nil).isEmpty && bloomUpdateFeedParameters(code:"not-a-code").isEmpty && bloomUpdateFeedParameters(code:String(repeating:"A",count:32)).isEmpty,"no valid code: nothing sent")
} else if mode=="automatic-admission" {
    let sender=Sender();let gate=BloomUpdateAdmission(send:sender.send,clock:{100})
    gate.begin(automatic:true,ready:{},failed:{_ in})
    assertTrue(sender.requests[0]["automatic"] as? Bool == true && Set(sender.requests[0].keys)==Set(["action","requestId","automatic"]),"automatic prepare")
    let manual=Sender();BloomUpdateAdmission(send:manual.send,clock:{100}).begin(ready:{},failed:{_ in})
    assertTrue(Set(manual.requests[0].keys)==Set(["action","requestId"]),"a person's install has no automatic flag")
    let reuse=Sender();BloomUpdateAdmission(send:reuse.send,clock:{100}).begin(automatic:true,requestId:fixtureID,ready:{},failed:{_ in})
    assertTrue(reuse.requests[0]["requestId"] as? String == fixtureID,"termination reuses the probe's request, so the same reservation comes back")
    let bad=Sender();BloomUpdateAdmission(send:bad.send,clock:{100}).begin(requestId:"not-a-uuid",ready:{},failed:{_ in})
    let fresh=bad.requests[0]["requestId"] as? String ?? ""
    assertTrue(fresh != "not-a-uuid" && UUID(uuidString:fresh) != nil,"a malformed reused id is replaced")
} else {
    var now:TimeInterval=100
    let sender=Sender();let gate=BloomUpdateAdmission(send:sender.send,clock:{now})
    var ready=0;var failures:[String]=[]
    func begin(){gate.begin(ready:{ready+=1},failed:{failures.append($0)})}
    begin()
    assertTrue(sender.requests[0]["action"] as? String == "prepare","prepare first")
    let requestID=sender.requests[0]["requestId"] as? String ?? ""
    assertTrue(UUID(uuidString:requestID) != nil && requestID==requestID.lowercased(),"canonical id")
    if mode=="success" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);assertTrue(ready==0,"no termination before commit")
        assertTrue(sender.requests[1]["action"] as? String == "commit","commit second")
        sender.reply(1,200,["ready":true,"lease":leaseID,"expiresInSeconds":30]);assertTrue(ready==1 && failures.isEmpty,"commit authorizes termination")
        gate.cancel();assertTrue(sender.requests[2]["action"] as? String == "release","release known lease on cancel")
    } else if mode=="delayed-commit" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);now=131
        sender.reply(1,200,["ready":true,"lease":leaseID,"expiresInSeconds":30])
        assertTrue(ready==0 && failures.count==1,"expired main queue callback refuses termination")
    } else if mode=="missing-expiry" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);sender.reply(1,200,["ready":true,"lease":leaseID])
        assertTrue(ready==0 && failures.count==1,"unknown commit lifetime refuses termination")
    } else if mode=="busy" {
        sender.reply(0,409,["ready":false,"reason":"model-switch"])
        assertTrue(ready==0 && failures.count==1 && sender.requests.count==1,"busy leaves collector running")
    } else if mode=="bad-prepare" {
        sender.reply(0,200,["ready":true,"lease":"not-a-uuid"])
        assertTrue(ready==0 && failures.count==1 && sender.requests.count==1,"malformed prepare fails closed")
    } else if mode=="failed-commit" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);sender.reply(1,409,["ready":false])
        assertTrue(ready==0 && failures.count==1,"expired commit refuses termination")
        assertTrue(sender.requests[2]["action"] as? String == "release","failed commit releases lease")
    } else if mode=="wrong-lease" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);sender.reply(1,200,["ready":true,"lease":fixtureID])
        assertTrue(ready==0 && failures.count==1,"mismatched commit refuses termination")
    } else if mode=="cancelled-prepare" {
        gate.cancel();sender.reply(0,200,["ready":true,"lease":leaseID])
        assertTrue(ready==0 && failures.isEmpty,"cancelled attempt does not terminate")
        assertTrue(sender.requests[1]["action"] as? String == "release","late prepare lease released")
    } else if mode=="cancelled-commit" {
        sender.reply(0,200,["ready":true,"lease":leaseID]);gate.cancel();sender.reply(1,200,["ready":true,"lease":leaseID])
        assertTrue(ready==0 && failures.isEmpty,"late commit cannot terminate cancelled attempt")
        assertTrue(sender.requests[2]["action"] as? String == "release","cancelled commit releases lease")
    } else if mode=="network-failure" {
        sender.reply(0,0,nil);assertTrue(ready==0 && failures.count==1,"network error fails closed")
    } else if mode=="replaced-attempt" {
        begin();sender.reply(0,200,["ready":true,"lease":leaseID])
        assertTrue(ready==0 && failures.isEmpty,"old attempt has no effect")
        assertTrue(sender.requests[2]["action"] as? String == "release","old lease released")
    } else {exit(2)}
}
print("passed "+mode)
"""
        )
        cls.binary = compile_swift(runner.read_text())

    def run_case(self, name):
        subprocess.run(
            [str(self.binary), name], check=True, capture_output=True, text=True, timeout=5
        )

    def test_daily_code_is_32_random_lowercase_hex(self):
        self.run_case('daily-code-format')

    def test_daily_code_changes_with_the_us_central_day_and_old_code_is_dropped(self):
        self.run_case('daily-code-day')

    def test_daily_code_sends_nothing_when_random_fails(self):
        self.run_case('daily-code-random-fails')

    def test_feed_parameters_carry_exactly_one_daily_code(self):
        self.run_case('feed-parameters')

    def test_updater_wires_only_the_daily_code_and_no_system_profile(self):
        source = (ROOT / 'Updates.swift').read_text()
        self.assertIn(
            'func feedParameters(for updater: SPUUpdater, sendingSystemProfile: Bool) -> [[String: String]] {\n'
            '        bloomUpdateFeedParameters(code: bloomDailyUpdateCode())\n    }',
            source,
        )
        self.assertIn('func allowedSystemProfileKeys(for updater: SPUUpdater) -> [String]? { [] }', source)
        self.assertEqual(source.count('bloomDailyUpdateCode('), 2)  # its definition and the feed
        self.assertIn('controller.updater.userAgentString = "BloomGauge-Updater/\\(version)"', source)
        for logging in ('NSLog', 'os_log', 'Logger(', 'print(', 'debugPrint('):
            self.assertNotIn(logging, source)
        # No copy of a feed URL (and so of an old code) stays in the app's URL cache on disk.
        no_cache = 'URLCache.shared = URLCache(memoryCapacity: 0, diskCapacity: 0, directory: nil)'
        self.assertIn(no_cache, source)
        self.assertLess(source.index(no_cache), source.index('controller = SPUStandardUpdaterController('))

    def test_quiet_install_waits_for_a_quiet_moment(self):
        self.run_case('quiet-policy')

    def test_quiet_install_goes_ahead_without_a_running_collector(self):
        self.run_case('quiet-step')

    def test_what_holds_a_waiting_update_is_one_rule_and_due_agrees(self):
        self.run_case('quiet-rule')

    def test_status_after_an_error_is_decided_by_the_error(self):
        self.run_case('status-after-error')

    def test_one_early_check_after_an_update_never_a_loop(self):
        self.run_case('post-update-check')

    def test_the_wait_is_capped_after_a_day_in_the_tick(self):
        """App.swift's tick: the first day exactly as before; after a day the person's activity
        and the front app don't matter, an open sheet is closed as Cancel (then the next tick
        installs), and the probe drops the soft holds while keeping the hard ones."""
        app = (ROOT / 'App.swift').read_text()
        tick = app.split('func quietInstallTick(){', 1)[1].split('func beginQuietInstall(', 1)[0]
        self.assertNotIn('NSApp.isActive', tick)
        self.assertIn(
            'sheetOpen:BloomQuietInstallPolicy.sheetBlocks(sheetOpen:sheetOpen,waiting:waiting)', tick
        )
        self.assertLess(tick.index('BloomQuietInstallPolicy.due('), tick.index('if sheetOpen {closeSheetForUpdate();return}'))
        self.assertLess(tick.index('if sheetOpen {closeSheetForUpdate();return}'), tick.index('if step == .direct'))
        self.assertIn('let automatic=BloomQuietInstallPolicy.automatic(waiting:waiting)', tick)
        self.assertIn('bloomProbeQuietInstall(send:send,automatic:automatic)', tick)
        # Once a minute while it waits: the rule for problem reports, and the phone's Install now.
        self.assertLess(tick.index('updates.blockingRule=BloomQuietInstallPolicy.rule('), tick.index('sendUpdateState()'))
        self.assertLess(tick.index('sendUpdateState()'), tick.index('guard step != .wait'))
        close = app.split('func closeSheetForUpdate(){', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('guard let sheet=window.attachedSheet else{return}', close)
        self.assertIn('panel.cancel(nil)', close)
        self.assertIn('window.endSheet(sheet,returnCode:.cancel)', close)
        # The handlers a closed sheet reaches treat anything but their OK as Cancel.
        self.assertIn('guard response == .alertFirstButtonReturn else{self.finishCachePermission(command,"cancelled");return}', app)
        self.assertIn('guard response == .OK,let url=panel.url else{self.diagnosticsResult(requestId,"cancelled");return}', app)
        # A quit while the cache permission's sheet is open is still refused (its administrator step).
        self.assertIn('if cachePermissionOpen{if quiet != nil {release();postponeQuietInstall()};return .terminateCancel}', app)

    def test_the_phone_install_takes_install_update_now(self):
        app = (ROOT / 'App.swift').read_text()
        send = app.split('func sendUpdateState(){', 1)[1].split('func publishUpdateStatus(', 1)[0]
        self.assertIn('if status==200,reply?["installNow"] as? Bool==true {self?.phoneInstallNow()}', send)
        phone = send.split('func phoneInstallNow(){', 1)[1]
        self.assertIn('updateWaiting:updates.quietInstallWaiting', phone)
        self.assertIn('busy:quietPending != nil || pendingTermination || quitting || quietProbeInFlight || updates.installing || cachePermissionOpen', phone)
        self.assertIn('updates.installNow(nil)', phone)
        # Landing while a quiet probe asks the collector: kept, and run when the probe gives up.
        self.assertIn('if quietProbeInFlight,updates?.quietInstallWaiting==true {phoneInstallWanted=true;return}', phone)
        self.assertEqual(app.count('self.phoneInstallAfterProbe()'), 2)
        self.assertIn('phoneInstallWanted=false\n', app.split('func beginQuietInstall(', 1)[1][:200])
        # Install Update Now that Sparkle never follows with a quit goes back to waiting.
        self.assertIn('self.manualInstallAt=ProcessInfo.processInfo.systemUptime', app)
        self.assertIn('if fromSparkle {manualInstallAt=nil}', app)
        self.assertIn('if updates?.installing==true {updates?.quietInstallPostponed()}', app)
        self.assertNotIn('installQuietly', phone)
        self.assertNotIn('beginQuietInstall', phone)

    def test_the_early_check_runs_once_per_launch_and_only_as_sparkle_could(self):
        app = (ROOT / 'App.swift').read_text()
        self.assertEqual(app.count('scheduleCheckAfterUpdate(quietRelaunch:relaunch != nil)'), 1)
        launch = app.split('func applicationDidFinishLaunching(', 1)[1].split('func scheduleCheckAfterUpdate(', 1)[0]
        self.assertLess(launch.index('if relaunch == .quit'), launch.index('scheduleCheckAfterUpdate('))
        self.assertLess(launch.index('updates?.start()'), launch.index('scheduleCheckAfterUpdate('))
        schedule = app.split('func scheduleCheckAfterUpdate(', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('DispatchQueue.main.asyncAfter(deadline:.now()+BloomQuietInstallPolicy.postUpdateCheckDelay)', schedule)
        self.assertEqual(schedule.count('checkAfterUpdate('), 1)
        swift = (ROOT / 'Updates.swift').read_text()
        check = swift.split('func checkAfterUpdate(launched: Date) -> Bool {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('guard automaticUpdates, quietInstall == nil, !updater.sessionInProgress, updater.canCheckForUpdates', check)
        self.assertIn('if let last = updater.lastUpdateCheckDate, last >= launched { return false }', check)
        self.assertEqual(swift.count('checkForUpdatesInBackground()'), 1)

    def test_abort_and_cycle_end_use_the_error_not_the_previous_status(self):
        swift = (ROOT / 'Updates.swift').read_text()
        abort = swift.split('didAbortWithError error: Error) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('bloomStatusAfterError(domain: failure.domain, code: failure.code, current: status)', abort)
        self.assertNotIn('status != "up-to-date"', abort)
        cycle = swift.split('didFinishUpdateCycleFor updateCheck: SPUUpdateCheck, error: Error?) {', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('bloomStatusAfterError(', cycle)
        # Still: "up-to-date" is set on no update, and a held update stops checks (capped above).
        self.assertIn('status = "up-to-date"; errorMessage = nil; changed?()', swift)
        hold = swift.split('willInstallUpdateOnQuit item: SUAppcastItem', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('return true', hold)

    def test_restart_to_update_is_offered_after_a_day_or_with_the_service_down(self):
        self.run_case('restart-offer')

    def test_restart_to_update_runs_install_update_now_from_the_menu_and_the_page(self):
        """The status menu's item and the page's button both take Install Update Now's path
        (installNowRequested: the usual safety check while the collector runs), and the page
        says the same words as the menu."""
        app = (ROOT / 'App.swift').read_text()
        self.assertIn('@objc func restartToUpdate(){updates?.installNow(nil)}', app)
        self.assertIn(
            'if command.action=="install-now",updates.quietInstallWaiting{updates.installNow(nil)}', app
        )
        self.assertIn(
            'self.quietIntent=false;self.dropQuietProbe()\n'
            '            self.manualInstallAt=ProcessInfo.processInfo.systemUptime\n'
            '            self.updates?.installQuietly()',
            app
        )
        self.assertIn('"restartSuggested":restartOffer()', app)
        refresh = app.split('func refreshRestartOffer(){', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('[restartItem,restartNoteItem,restartSeparator]', refresh)
        for caller in (
            'refreshRestartOffer()  // a day may have passed, or the collector stopped',
            'refreshRestartOffer()  // an update waiting can install from the status menu now',
            'self.refreshRestartOffer()\n',
            'self?.refreshRestartOffer();self?.publishUpdateStatus()',
        ):
            self.assertIn(caller, app)
        swift = (ROOT / 'Updates.swift').read_text()
        note = swift.split('let bloomRestartToUpdateNote = "', 1)[1].split('"', 1)[0]
        page = (ROOT.parent / 'lib' / 'update-status.ts').read_text()
        self.assertIn("'%s'" % note, page)
        panel = (ROOT.parent / 'components' / 'dashboard' / 'update-settings.tsx').read_text()
        self.assertIn("onClick={() => send('install-now')}", panel)
        self.assertIn('Restart to update', panel)

    def test_quiet_tick_skips_only_the_collector_check_when_it_is_down(self):
        """App.swift's tick: step decides before the timing rules, and only .direct skips the
        probe (no reservation); a quit from Sparkle still finds no running collector and
        terminates at once, as a person's Quit does."""
        app = (ROOT / 'App.swift').read_text()
        tick = app.split('func quietInstallTick(){', 1)[1].split('func postponeQuietInstall(){', 1)[0]
        self.assertIn('collectorRunning:collector?.isRunning==true', tick)
        self.assertNotIn('collector?.isRunning==true else{return}', tick)
        self.assertLess(tick.index('guard step != .wait'), tick.index('BloomQuietInstallPolicy.due('))
        self.assertLess(tick.index('BloomQuietInstallPolicy.due('), tick.index('if step == .direct'))
        self.assertIn('beginQuietInstall(automatic:automatic,probe:nil)', tick)
        self.assertIn('guard let process=collector,process.isRunning else{return .terminateNow}', app)

    def test_relaunch_restores_window_without_taking_focus(self):
        self.run_case('relaunch-window')

    def test_quiet_probe_never_keeps_a_reservation(self):
        self.run_case('probe')

    def test_the_collector_hears_the_update_state_in_its_own_shape(self):
        self.run_case('update-state')

    def test_where_bloomgauge_runs_from(self):
        self.run_case('location')

    def test_outside_applications_the_app_says_why_and_how_to_move_it(self):
        self.run_case('location-notice')

    def test_the_page_and_the_menu_say_the_same_about_applications(self):
        """Updates.swift's title, reasons and steps are lib/update-status.ts locationNotice's;
        the status menu offers the notice only outside Applications, and the page hears where
        the app runs from in the status snapshot. Nothing is blocked."""
        import re

        swift = (ROOT / 'Updates.swift').read_text()
        page = (ROOT.parent / 'lib' / 'update-status.ts').read_text()
        title = swift.split('let bloomLocationTitle = "', 1)[1].split('"', 1)[0]
        steps = swift.split('let bloomLocationSteps = [', 1)[1].split(']', 1)[0]
        reasons = swift.split('func bloomLocationReason(', 1)[1].split('\n}\n', 1)[0]
        words = [title] + re.findall(r'"([^"]+)"', steps) + re.findall(r'return "([^"]+)"', reasons)
        self.assertEqual(len(words), 7)
        for text in words:
            self.assertIn("'%s'" % text, page)
        app = (ROOT / 'App.swift').read_text()
        self.assertIn('if bloomLocationReason(appLocation) != nil {', app)
        self.assertIn('"location":appLocation.rawValue', app)
        notice = app.split('@objc func showLocationNotice(){', 1)[1].split('\n    }\n', 1)[0]
        self.assertIn('alert.beginSheetModal(for:window)', notice)
        self.assertNotIn('terminate', notice)
        overview = (ROOT.parent / 'app' / 'page.tsx').read_text()
        self.assertIn(
            '<NetworkOutageBanner health={data?.networkHealth} />\n                <AppLocationNotice />',
            overview,
        )
        panel = (ROOT.parent / 'components' / 'dashboard' / 'update-settings.tsx').read_text()
        self.assertIn('<LocationSteps location={state.location} />', panel)

    def test_refusals_are_recorded_where_a_quiet_install_stops(self):
        """App.swift: every place a quiet install gives up records why, and the collector
        hears the state on every change and whenever it starts."""
        app = (ROOT / 'App.swift').read_text()
        for code in ('installer-silent', 'confirm-failed', 'collector-slow'):
            self.assertEqual(app.count('quietRefused("%s")' % code), 1, code)
        self.assertIn('self.updates?.quietRefused(refusal ?? "other")', app)
        self.assertIn('self?.publishUpdateStatus();self?.sendUpdateState()', app)
        self.assertIn('self.localURL=url;self.anotherCopyRetries=0\n                self.sendUpdateState()', app)

    def test_automatic_admission_sends_soft_hold_flag(self):
        self.run_case('automatic-admission')

    def test_bridge_accepts_only_explicit_strict_actions(self):
        self.run_case('bridge')

    def test_bridge_rejects_non_native_origins_and_subframes(self):
        self.run_case('origin')

    def test_termination_requires_committed_matching_lease(self):
        self.run_case('success')

    def test_busy_model_prevents_termination(self):
        self.run_case('busy')

    def test_delayed_commit_callback_cannot_terminate(self):
        self.run_case('delayed-commit')

    def test_commit_without_expiry_fails_closed(self):
        self.run_case('missing-expiry')

    def test_malformed_prepare_fails_closed(self):
        self.run_case('bad-prepare')

    def test_expired_commit_releases_without_termination(self):
        self.run_case('failed-commit')

    def test_wrong_commit_lease_fails_closed(self):
        self.run_case('wrong-lease')

    def test_cancelled_prepare_releases_late_lease(self):
        self.run_case('cancelled-prepare')

    def test_cancelled_commit_cannot_terminate(self):
        self.run_case('cancelled-commit')

    def test_network_failure_preserves_collector(self):
        self.run_case('network-failure')

    def test_old_attempt_cannot_terminate_new_attempt(self):
        self.run_case('replaced-attempt')


if __name__ == '__main__':
    unittest.main()
