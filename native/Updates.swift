import AppKit
import Sparkle
import CoreFoundation
import Security

// BEGIN update bridge policy (compiled directly by its regression test).
func isBloomUpdateFrame(_ url:URL?,localURL:URL?,isMainFrame:Bool,belongsToDashboard:Bool)->Bool {
    guard belongsToDashboard,isMainFrame,let url=url,let localURL=localURL,let port=localURL.port else{return false}
    return localURL.scheme=="http" && localURL.host=="127.0.0.1" &&
        url.scheme=="http" && url.host=="127.0.0.1" && url.port==port && url.user==nil && url.password==nil
}
final class BloomLocalUpdateSessionDelegate:NSObject,URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,
                    newRequest request:URLRequest,completionHandler:@escaping (URLRequest?)->Void){completionHandler(nil)}
}
struct BloomUpdateBridgeCommand {
    let action: String
    let requestId: String
    let enabled: Bool?
    init?(_ value: Any) {
        guard let body = value as? [String: Any], let action = body["action"] as? String,
              ["status", "check", "set-automatic", "install-now"].contains(action),
              let requestId = body["requestId"] as? String, UUID(uuidString: requestId) != nil else { return nil }
        let keys = Set(body.keys)
        if action == "set-automatic" {
            guard keys == Set(["action", "requestId", "enabled"]), let value = body["enabled"],
                  CFGetTypeID(value as CFTypeRef) == CFBooleanGetTypeID(), let enabled = value as? Bool else { return nil }
            self.enabled = enabled
        } else {
            guard keys == Set(["action", "requestId"]) else { return nil }
            self.enabled = nil
        }
        self.action = action; self.requestId = requestId
    }
}

// A short, native-only backend lease closes the gap between checking whether a
// model command is active and asking the collector to exit. This class performs
// no provider commands and never changes optimizer mode.
final class BloomUpdateAdmission {
    typealias Send = ([String: Any], @escaping (Int, [String: Any]?) -> Void) -> Void
    private let send: Send
    private let clock: () -> TimeInterval
    private var attempt: UUID?
    private var lease: String?
    init(send: @escaping Send, clock: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) { self.send = send; self.clock = clock }
    /// automatic: a quiet install also waits for trials and recoveries (update_guard soft holds).
    /// requestId: a quiet install reuses its probe's request, so the reservation the probe
    /// took (prepare is idempotent per request) covers the whole way to termination.
    func begin(automatic: Bool = false, requestId: String? = nil, ready: @escaping () -> Void, failed: @escaping (String) -> Void) {
        cancel()
        let id = UUID(); attempt = id
        let request = requestId.flatMap { UUID(uuidString: $0) != nil && $0 == $0.lowercased() ? $0 : nil } ?? id.uuidString.lowercased()
        var prepare: [String: Any] = ["action": "prepare", "requestId": request]
        if automatic { prepare["automatic"] = true }
        send(prepare) { [weak self] status, body in
            guard let self = self else { return }
            let candidate = body?["lease"] as? String
            guard self.attempt == id else {
                if let candidate = candidate, UUID(uuidString: candidate) != nil { self.release(candidate) }
                return
            }
            guard status == 200, body?["ready"] as? Bool == true,
                  let token = candidate, UUID(uuidString: token) != nil else {
                self.cancel()
                failed(status == 409 ? "BloomGauge is switching or warming a model. Wait for it to finish, then install the update again. Your current work and Manager settings have not changed." : "BloomGauge could not confirm that an update is safe right now. Let the dashboard reconnect, then install the update again.")
                return
            }
            self.lease = token
            let commitStarted = self.clock()
            self.send(["action": "commit", "lease": token]) { [weak self] status, body in
                guard let self = self, self.attempt == id else { return }
                let elapsed = self.clock() - commitStarted
                let expiry = body?["expiresInSeconds"] as? NSNumber
                guard status == 200, body?["ready"] as? Bool == true,
                      body?["lease"] as? String == token,
                      let expiry = expiry, CFGetTypeID(expiry) != CFBooleanGetTypeID(),
                      expiry.doubleValue.isFinite, expiry.doubleValue > 1, expiry.doubleValue <= 30,
                      elapsed.isFinite, elapsed >= 0, elapsed < expiry.doubleValue - 1 else {
                    self.cancel(); failed("The update safety check expired or failed. Install the update again. No model was stopped."); return
                }
                ready()
            }
        }
    }
    func cancel() {
        attempt = nil
        if let token = lease { lease = nil; release(token) }
    }
    private func release(_ token: String) { send(["action": "release", "lease": token]) { _, _ in } }
}

// Quiet installs (automatic updates are on by default). Sparkle downloads an update
// in the background and hands BloomGauge an install-now block; BloomGauge uses it
// only at a quiet moment, so the relaunch never interrupts the person or a model change.
// While a downloaded update waits, Sparkle checks for nothing newer (willInstallUpdateOnQuit
// returns true), so the wait is capped: after a day only the collector's hard holds (a model
// switch, warm-up, queued switch or provider command; BloomGauge closing) can delay it.
enum BloomQuietInstallPolicy {
    static let settleSeconds: TimeInterval = 120        // after the download is ready
    static let afterLaunchSeconds: TimeInterval = 600   // let the collector and model settle
    static let userIdleSeconds: TimeInterval = 600      // no keyboard, mouse or trackpad input
    static let impatientSeconds: TimeInterval = 86_400  // after a day: only the hard holds wait
    static let retrySeconds: TimeInterval = 300
    /// The update has waited a day (wall clock, so sleep counts): the person's activity, an
    /// open sheet and the soft holds no longer hold it.
    static func capped(waiting: TimeInterval) -> Bool { waiting >= impatientSeconds }
    /// The first rule that holds a waiting update back now (the problem report's blockingRule;
    /// the tick installs only on .none). In order: an install, quit or probe already under way;
    /// an open sheet (the first day only; after it the sheet is closed as Cancel); the download
    /// settling; BloomGauge just launched; the first day, the person not away ten minutes.
    /// After a day neither the person's activity nor the front app matters (.front is never
    /// returned now; the collector still accepts it from older builds' reports).
    static func rule(busy: Bool, sheetOpen: Bool, waiting: TimeInterval, sinceLaunch: TimeInterval, userIdle: TimeInterval) -> BloomQuietRule {
        if busy { return .busy }
        if sheetOpen { return .sheet }
        guard waiting.isFinite, waiting >= settleSeconds else { return .settle }
        guard sinceLaunch.isFinite, sinceLaunch >= afterLaunchSeconds else { return .launch }
        if capped(waiting: waiting) { return .none }
        return userIdle.isFinite && userIdle >= userIdleSeconds ? .none : .idle
    }
    /// The timing rules alone (rule without busy or a sheet). Before a day has passed the person
    /// must have been away for ten minutes; after it, any moment ten minutes after launch will do.
    static func due(waiting: TimeInterval, sinceLaunch: TimeInterval, userIdle: TimeInterval) -> Bool {
        rule(busy: false, sheetOpen: false, waiting: waiting, sinceLaunch: sinceLaunch, userIdle: userIdle) == .none
    }
    /// An open sheet (cache permission, saving diagnostics) holds the update for the first day only.
    static func sheetBlocks(sheetOpen: Bool, waiting: TimeInterval) -> Bool { sheetOpen && !capped(waiting: waiting) }
    /// Soft holds (excursions, trials, recoveries) apply for the first day only, so a state
    /// that never clears cannot keep a Mac on an old version.
    static func automatic(waiting: TimeInterval) -> Bool { !capped(waiting: waiting) }
    /// What one tick of the quiet-install timer may do, before the timing rules (due). Every
    /// rule but the collector's is the same either way: Update automatically on, a downloaded
    /// update waiting, no install or quit already under way, no sheet open. While the collector
    /// runs, its safety check decides (probe). While it is down (stopped, restarting, or given
    /// up after repeated exits) nothing can be switching or warming, so the install goes ahead
    /// without its reservation (direct), the way a person's Quit already does.
    static func step(automatic: Bool, updateWaiting: Bool, busy: Bool, sheetOpen: Bool, collectorRunning: Bool) -> BloomQuietStep {
        guard automatic, updateWaiting, !busy, !sheetOpen else { return .wait }
        return collectorRunning ? .probe : .direct
    }
    /// Offer Restart to Update (status menu and the App updates panel) when the quiet path may
    /// not find its moment: a downloaded update has waited a day, or the collector is down.
    /// Never while an install or quit is under way. It runs Install Update Now: the usual
    /// safety check when the collector runs.
    static func offerRestart(updateWaiting: Bool, waiting: TimeInterval, collectorRunning: Bool, busy: Bool) -> Bool {
        guard updateWaiting, !busy else { return false }
        return !collectorRunning || waiting >= impatientSeconds
    }
    /// The phone's Install now (update_guard.py NativeUpdateState.ask_install, handed over in the
    /// reply to the app's state): Install Update Now, when an update waits and nothing is under way.
    static func phoneInstall(updateWaiting: Bool, busy: Bool) -> Bool { updateWaiting && !busy }
    /// One background check soon after BloomGauge restarts into a new version: the install
    /// just done may have been an old download (no checks while it waited), and Sparkle's own
    /// schedule waits an hour after an install. Never twice in six hours (a release whose app
    /// and feed disagree on the version can't make it check, install and relaunch in a loop).
    static let postUpdateCheckDelay: TimeInterval = 180
    static let postUpdateCheckSpacing: TimeInterval = 21_600
    static func postUpdateCheck(previousVersion: String?, currentVersion: String?, quietRelaunch: Bool,
                                lastEarlyCheck: TimeInterval?, now: TimeInterval) -> Bool {
        let updated = quietRelaunch || (previousVersion != nil && currentVersion != nil && previousVersion != currentVersion)
        guard updated, now.isFinite else { return false }
        guard let last = lastEarlyCheck, last.isFinite, last <= now else { return true }
        return now - last >= postUpdateCheckSpacing
    }
}
/// Why a waiting update hasn't installed quietly yet, by the app's own rules (the collector's
/// refusals are lastRefusal). update_guard.py BLOCKING_RULES holds the same list.
enum BloomQuietRule: String, CaseIterable { case launch, settle, idle, front, sheet, busy, none }
let bloomLastLaunchedVersionKey = "BloomLastLaunchedVersion"
let bloomPostUpdateCheckKey = "BloomPostUpdateCheckAt"

/// Sparkle's error domain and its "no new update" code (SUErrors.h SUNoUpdateError).
let bloomSparkleErrorDomain = "SUSparkleErrorDomain"
let bloomSparkleNoUpdateError = 1001
/// The status after Sparkle aborts or ends a cycle with an error, decided by the error alone:
/// "no new update" is up to date, anything else an error. A person's install the safety check
/// refused ("blocked") keeps its explanation.
func bloomStatusAfterError(domain: String, code: Int, current: String) -> String {
    if current == "blocked" { return "blocked" }
    return domain == bloomSparkleErrorDomain && code == bloomSparkleNoUpdateError ? "up-to-date" : "error"
}
/// The error's words, with a short code for support (Sparkle's own number, or the system's).
func bloomUpdateErrorText(domain: String, code: Int) -> String {
    let prefix = domain == bloomSparkleErrorDomain ? "" : (domain == NSURLErrorDomain ? "network " : "system ")
    return "The update could not complete. Check your connection or try Check now again. (Code \(prefix)\(code))"
}
/// Restart to Update's words (lib/update-status.ts restartNote says the same). Only BloomGauge
/// and its local service restart; Darkbloom runs on its own (launchd) and keeps serving.
let bloomRestartToUpdateTitle = "Restart to Update"
let bloomRestartToUpdateNote = "BloomGauge restarts in a few seconds. Darkbloom keeps running."
enum BloomQuietStep: Equatable { case wait, probe, direct }

/// A granted quiet-install probe: the collector's reservation (at most a minute) that
/// keeps new model work from starting until the install finishes or is released.
/// A quiet install started while the collector was down has none.
struct BloomQuietProbe { let requestId: String; let lease: String }
/// Asks the collector whether a quiet install could start now. When it can, the
/// reservation is kept and handed to the termination admission (same requestId).
/// When it can't, `refusal` says why (bloomQuietRefusal), for problem reports.
func bloomProbeQuietInstall(send: @escaping BloomUpdateAdmission.Send, automatic: Bool, done: @escaping (_ probe: BloomQuietProbe?, _ refusal: String?) -> Void) {
    let request = UUID().uuidString.lowercased()
    var body: [String: Any] = ["action": "prepare", "requestId": request]
    if automatic { body["automatic"] = true }
    send(body) { status, reply in
        guard status == 200, reply?["ready"] as? Bool == true,
              let lease = reply?["lease"] as? String, UUID(uuidString: lease) != nil else {
            done(nil, bloomQuietRefusal(status: status, reply: reply)); return
        }
        done(BloomQuietProbe(requestId: request, lease: lease), nil)
    }
}

/// Why a quiet install didn't go ahead: the collector's own reason (update_guard.py's
/// UpdateBlocked reasons), or the app's: no answer from the collector, the safety check at
/// quit time said no, Sparkle never asked to quit, the collector didn't stop in time.
/// update_guard.py REFUSALS holds the same list; anything else is "other".
let bloomQuietRefusalCodes: Set<String> = [
    "collector-stopping", "model-switch", "model-warmup", "queued-switch", "provider-command",
    "excursion", "manager-recovery", "trial", "update-in-progress", "reservation-expired",
    "no-answer", "confirm-failed", "installer-silent", "collector-slow", "other",
]
func bloomQuietRefusal(status: Int, reply: [String: Any]?) -> String {
    if status == 0 { return "no-answer" }
    if status == 409, let reason = reply?["reason"] as? String, bloomQuietRefusalCodes.contains(reason) { return reason }
    return "other"
}
/// Refusals counted per waiting update, at most this many.
let bloomQuietRefusalLimit = 100_000

/// Where BloomGauge runs from. Sparkle can't replace an app on a read-only disk image or one
/// macOS runs from a temporary copy (App Translocation: opened from Downloads without moving it).
/// Anywhere under /Applications or ~/Applications is fine.
enum BloomAppLocation: String { case applications, diskImage = "disk-image", temporary, elsewhere }
func bloomAppLocation(path: String, home: String, readOnlyVolume: Bool) -> BloomAppLocation {
    let path = (path as NSString).standardizingPath
    let home = home.isEmpty ? "" : (home as NSString).standardizingPath
    if path.hasPrefix("/Applications/") || (home.count > 1 && path.hasPrefix(home + "/Applications/")) { return .applications }
    if path.contains("/AppTranslocation/") { return .temporary }
    if readOnlyVolume { return .diskImage }
    for temporary in ["/private/var/folders/", "/var/folders/", "/private/tmp/", "/tmp/"] where path.hasPrefix(temporary) {
        return .temporary
    }
    return .elsewhere
}

/// The notice while BloomGauge runs from outside Applications (the status menu's item and its
/// alert; lib/update-status.ts locationNotice says the same). Nothing else is blocked.
let bloomLocationMenuTitle = "Move BloomGauge to Applications…"
let bloomLocationTitle = "Move BloomGauge to your Applications folder"
let bloomLocationSteps = [
    "In Finder, drag BloomGauge into the Applications folder (from the disk image or your Downloads folder). If it’s already there, skip this step.",
    "Quit BloomGauge. Darkbloom keeps running.",
    "Open BloomGauge from the Applications folder.",
]
func bloomLocationReason(_ location: BloomAppLocation) -> String? {
    switch location {
    case .applications: return nil
    case .diskImage: return "BloomGauge is running from its disk image, so it can’t install updates."
    case .temporary: return "macOS is running BloomGauge from a temporary copy, so it can’t install updates."
    case .elsewhere: return "BloomGauge is running from outside your Applications folder, so updates may not install."
    }
}
/// The alert's text: why, then the steps, numbered.
func bloomLocationText(_ location: BloomAppLocation) -> String? {
    guard let reason = bloomLocationReason(location) else { return nil }
    let steps = bloomLocationSteps.enumerated().map { "\($0.offset + 1). \($0.element)" }
    return ([reason, ""] + steps).joined(separator: "\n")
}

/// What BloomGauge tells its collector about its own update, on every change and whenever the
/// collector starts (update_guard.py NativeUpdateState checks the same shape), so a problem
/// report can say why an update hasn't installed. Wall-clock seconds; no version or path.
/// lastCheck: Sparkle's last check (it also counts an install and relaunch as one).
/// blockingRule: the app's rule holding a waiting update (null when none waits). A time later
/// than `now` (a clock set back) is sent as null: the collector refuses future times.
func bloomUpdateStateBody(status: String, automatic: Bool, waitingSince: TimeInterval?, lastRefusal: String?,
                          refusals: Int, location: BloomAppLocation, lastCheck: TimeInterval? = nil,
                          blockingRule: BloomQuietRule? = nil, now: TimeInterval = Date().timeIntervalSince1970) -> [String: Any] {
    func seconds(_ value: TimeInterval?) -> Any {
        value.flatMap { $0.isFinite && $0 > 0 && $0 < 1e11 && $0 <= now + 60 ? Int($0) : nil } as Any? ?? NSNull()
    }
    let refusal: Any = lastRefusal.flatMap { bloomQuietRefusalCodes.contains($0) ? $0 : "other" } as Any? ?? NSNull()
    return ["action": "state", "status": status, "automatic": automatic, "waitingSince": seconds(waitingSince),
            "lastRefusal": refusal, "refusals": max(0, min(refusals, bloomQuietRefusalLimit)), "location": location.rawValue,
            "lastCheck": seconds(lastCheck), "blockingRule": blockingRule?.rawValue as Any? ?? NSNull()]
}
func bloomReleaseQuietProbe(_ probe: BloomQuietProbe, send: BloomUpdateAdmission.Send) {
    send(["action": "release", "lease": probe.lease]) { _, _ in }
}

/// How the window comes back after a quiet relaunch: as it was, never stealing focus.
/// quit: the person quit BloomGauge while Sparkle's installer was waiting to relaunch
/// it, so the updated app closes again at once.
enum BloomRelaunchWindow: String { case front, back, hidden, quit }
let quietRelaunchDefaultsKey = "BloomQuietRelaunch"
func bloomQuietRelaunchRecord(windowVisible: Bool, appActive: Bool, now: TimeInterval, frontApp: String? = nil) -> [String: Any] {
    var record: [String: Any] = ["at": now, "window": (windowVisible ? (appActive ? BloomRelaunchWindow.front : .back) : .hidden).rawValue]
    if !appActive, let front = frontApp, !front.isEmpty, front.count <= 255 { record["frontApp"] = front }
    return record
}
func bloomQuitRelaunchRecord(now: TimeInterval) -> [String: Any] { ["at": now, "window": BloomRelaunchWindow.quit.rawValue] }
/// The app that was in front when a quiet install began, to hand focus back to.
func bloomRelaunchFrontApp(_ saved: Any?) -> String? {
    guard let front = (saved as? [String: Any])?["frontApp"] as? String, !front.isEmpty, front.count <= 255 else { return nil }
    return front
}
/// nil means an ordinary launch. A record counts for 15 minutes after it was saved; a quit
/// record (saved as the app exits) only for 90 seconds, since the installer relaunches
/// within seconds, so a person opening BloomGauge again later is never closed by it.
func bloomRelaunchWindow(_ saved: Any?, now: TimeInterval) -> BloomRelaunchWindow? {
    guard let record = saved as? [String: Any], let at = record["at"] as? Double, at.isFinite,
          now >= at, now - at <= 900, let value = record["window"] as? String,
          let window = BloomRelaunchWindow(rawValue: value) else { return nil }
    return window == .quit && now - at > 90 ? nil : window
}
// Daily update-check code (Andrew, Oct 3; contract agreed with BK Release): every update
// check adds d=<code> to the feed URL, so the site can count Macs exactly, once per day.
// The code is 16 bytes from the system's secure random generator, made new when the US
// Central day changes and stored only as {day, code}, so the old code is overwritten. It is
// never derived from an ID, never logged or shown by BloomGauge, and never sent anywhere else.
// It is sent whether or not usage sharing is on. If the generator fails, nothing is sent.
// (Sparkle's own error log, on this Mac only, includes the feed URL when a check fails.)
let dailyUpdateCodeDefaultsKey = "BloomDailyUpdateCode"
let dailyUpdateCodeTimeZone = TimeZone(identifier: "America/Chicago") ?? TimeZone(secondsFromGMT: -21_600)!
/// Secure random bytes, or nil when the system generator fails (no fallback randomness).
func bloomSecureRandomBytes(_ count: Int) -> [UInt8]? {
    guard count > 0 else { return nil }
    var bytes = [UInt8](repeating: 0, count: count)
    let status = bytes.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, count, $0.baseAddress!) }
    return status == errSecSuccess ? bytes : nil
}
/// The calendar day of `now` in `timeZone` (US Central unless a test passes another), "YYYY-MM-DD".
func bloomDailyCodeDay(_ now: Date, timeZone: TimeZone = dailyUpdateCodeTimeZone) -> String {
    var calendar = Calendar(identifier: .gregorian); calendar.timeZone = timeZone
    let day = calendar.dateComponents([.year, .month, .day], from: now)
    return String(format: "%04d-%02d-%02d", day.year ?? 0, day.month ?? 0, day.day ?? 0)
}
/// 32 lowercase hex characters.
func bloomIsDailyCode(_ value: Any?) -> Bool {
    guard let code = value as? String, code.utf8.count == 32 else { return false }
    return code.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
}
/// Where the {day, code} record lives: the app's UserDefaults (tests use memory).
protocol BloomDailyCodeStore: AnyObject {
    func dictionary(forKey defaultName: String) -> [String: Any]?
    func set(_ value: Any?, forKey defaultName: String)
    func removeObject(forKey defaultName: String)
}
extension UserDefaults: BloomDailyCodeStore {}
/// Today's code: the saved one while the US Central day is the same, otherwise a new one that
/// replaces it. nil, with nothing kept, when the system random generator fails.
func bloomDailyUpdateCode(defaults: BloomDailyCodeStore = UserDefaults.standard, now: Date = Date(),
                          timeZone: TimeZone = dailyUpdateCodeTimeZone,
                          random: (Int) -> [UInt8]? = bloomSecureRandomBytes) -> String? {
    let day = bloomDailyCodeDay(now, timeZone: timeZone)
    if let saved = defaults.dictionary(forKey: dailyUpdateCodeDefaultsKey), Set(saved.keys) == ["day", "code"],
       saved["day"] as? String == day, bloomIsDailyCode(saved["code"]), let code = saved["code"] as? String {
        return code
    }
    guard let bytes = random(16), bytes.count == 16 else {
        defaults.removeObject(forKey: dailyUpdateCodeDefaultsKey); return nil
    }
    let code = bytes.map { String(format: "%02x", $0) }.joined()
    defaults.set(["day": day, "code": code], forKey: dailyUpdateCodeDefaultsKey)
    return code
}
/// Sparkle 2.10 appends each entry's key=value to the feed URL's query on every check,
/// scheduled or manual, whether or not it sends a system profile (it never does here:
/// allowedSystemProfileKeys is [] and SUEnableSystemProfiling is off). displayKey and
/// displayValue are only for Sparkle's profile prompt, which BloomGauge never shows.
func bloomUpdateFeedParameters(code: String?) -> [[String: String]] {
    guard let code = code, bloomIsDailyCode(code) else { return [] }
    return [["key": "d", "value": code, "displayKey": "Daily code", "displayValue": "Random, new each day"]]
}
// END update bridge policy.

// Sparkle owns checking, downloading, signatures and installation. Updates are
// automatic by default (Info.plist); the off switch sets both of Sparkle's saved
// preferences. A downloaded update waits for a quiet moment (App.swift) or for Quit.
// No second checker is introduced; besides the version in the User-Agent, each check
// carries only the random daily code (bloomDailyUpdateCode). The update's state goes only
// to the local collector, and leaves the Mac only inside a problem report the person reviews.
final class BloomUpdates: NSObject, SPUUpdaterDelegate, NSMenuItemValidation {
    private(set) var controller: SPUStandardUpdaterController!
    var changed: (() -> Void)?
    var cancelledInstallation: (() -> Void)?
    /// Install Update Now in the app menu; App.swift runs it with the usual safety check.
    var installNowRequested: (() -> Void)?
    private var installationRequested = false
    private var status = "idle"
    private var errorMessage: String?
    private var quietInstall: (() -> Void)?
    /// Wall-clock time the downloaded update started waiting (sleep counts toward a day).
    private(set) var waitingSince: TimeInterval?
    /// Why the waiting update last didn't install quietly, and how many times it didn't
    /// (bloomQuietRefusal codes). Kept until the next download starts waiting.
    private(set) var lastRefusal: String?
    private(set) var refusals = 0
    /// The app's rule holding the waiting update at the last quiet-install tick (App.swift).
    var blockingRule: BloomQuietRule?
    private weak var installNowItem: NSMenuItem?
    override init() {
        super.init()
        // Sparkle fetches the feed through the app's shared URL cache, and the site's no-cache
        // reply may still be stored on disk under its URL, which carries the daily code. Keep no
        // cached copies, so an old code is never kept. (BloomGauge's own requests are ephemeral.)
        URLCache.shared.removeAllCachedResponses()
        URLCache.shared = URLCache(memoryCapacity: 0, diskCapacity: 0, directory: nil)
        controller = SPUStandardUpdaterController(startingUpdater: false, updaterDelegate: self, userDriverDelegate: nil)
        // Only the app version, so bloomformac.com can count Macs per version; no other detail.
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
        controller.updater.userAgentString = "BloomGauge-Updater/\(version)"
    }
    func start() { controller.startUpdater() }
    func addMenuItems(to menu: NSMenu) {
        let check = menu.addItem(withTitle: "Check for Updates…", action: #selector(checkNow(_:)), keyEquivalent: "")
        check.target = self
        let now = menu.addItem(withTitle: "Install Update Now", action: #selector(installNow(_:)), keyEquivalent: "")
        now.target = self; now.isHidden = true; installNowItem = now
        let automatic = menu.addItem(withTitle: "Update Automatically", action: #selector(toggleAutomaticChecks(_:)), keyEquivalent: "")
        automatic.target = self
    }
    var automaticUpdates: Bool {
        controller.updater.automaticallyChecksForUpdates && controller.updater.automaticallyDownloadsUpdates
    }
    var quietInstallWaiting: Bool { quietInstall != nil }
    /// An install was just started and Sparkle hasn't asked to quit yet.
    var installing: Bool { status == "installing" }
    /// Sparkle's installer was told to install and relaunch and is waiting for the app to
    /// quit. It stays armed until the update installs or Sparkle aborts.
    private(set) var installerArmed = false
    /// Starts the downloaded update's install and relaunch. App.swift decides when.
    func installQuietly() {
        guard let install = quietInstall else { return }
        // Sparkle sends willInstallUpdate only the first time; arm the safe termination
        // on every attempt so a retry never becomes an ordinary quit.
        installationRequested = true; installerArmed = true
        status = "installing"; errorMessage = nil; changed?()
        install()
    }
    @objc func installNow(_ sender: Any?) { installNowRequested?() }
    /// A quiet attempt could not finish. Disarm, so a later Quit is an ordinary quit.
    func quietInstallPostponed() {
        installationRequested = false
        status = quietInstall == nil ? "idle" : "ready-to-install"; errorMessage = nil; changed?()
    }
    /// A quiet install of the waiting update didn't go ahead (a bloomQuietRefusal code).
    func quietRefused(_ reason: String) {
        lastRefusal = bloomQuietRefusalCodes.contains(reason) ? reason : "other"
        refusals = min(refusals + 1, bloomQuietRefusalLimit)
        changed?()
    }
    /// The collector's copy of this state (bloomUpdateStateBody).
    func stateBody(location: BloomAppLocation) -> [String: Any] {
        bloomUpdateStateBody(status: status, automatic: automaticUpdates, waitingSince: waitingSince,
                             lastRefusal: lastRefusal, refusals: refusals, location: location,
                             lastCheck: controller.updater.lastUpdateCheckDate?.timeIntervalSince1970,
                             blockingRule: quietInstall == nil ? nil : blockingRule)
    }
    /// The wall clock was set back past the moment the update started waiting: count the day
    /// from now, so the wait can't be held until the clock catches up.
    func waitingClockWentBack(now: TimeInterval) {
        guard let since = waitingSince, now.isFinite, since > now + 60 else { return }
        waitingSince = now; changed?()
    }
    /// One background check (BloomQuietInstallPolicy.postUpdateCheck), only when Sparkle could
    /// start one itself: Update automatically on, no session or downloaded update, no check
    /// since `launched` (Sparkle may have checked by itself). True when it was started.
    func checkAfterUpdate(launched: Date) -> Bool {
        let updater = controller.updater
        guard automaticUpdates, quietInstall == nil, !updater.sessionInProgress, updater.canCheckForUpdates else { return false }
        if let last = updater.lastUpdateCheckDate, last >= launched { return false }
        updater.checkForUpdatesInBackground()
        return true
    }
    @objc func checkNow(_ sender: Any?) {
        guard controller.updater.canCheckForUpdates else { changed?(); return }
        status = "checking"; errorMessage = nil; changed?()
        controller.checkForUpdates(sender)
    }
    /// The one switch: on = check, download and install automatically; off = none of these.
    /// An update already downloaded stays ready: it installs when the app quits or with
    /// Install Update Now, and quietly again if the switch is turned back on.
    func setAutomaticChecks(_ enabled: Bool) {
        controller.updater.automaticallyChecksForUpdates = enabled
        controller.updater.automaticallyDownloadsUpdates = enabled
        errorMessage = nil; changed?()
    }
    @objc func toggleAutomaticChecks(_ sender: NSMenuItem) {
        setAutomaticChecks(!automaticUpdates)
        sender.state = automaticUpdates ? .on : .off
    }
    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        if menuItem.action == #selector(checkNow(_:)) { return controller.updater.canCheckForUpdates }
        if menuItem.action == #selector(installNow(_:)) { return quietInstall != nil }
        menuItem.state = automaticUpdates ? .on : .off
        return true
    }
    func snapshot(requestId: String? = nil) -> [String: Any] {
        ["requestId": requestId as Any? ?? NSNull(), "available": true,
         "installedVersion": Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Unknown",
         "automaticChecks": controller.updater.automaticallyChecksForUpdates,
         "automaticUpdates": automaticUpdates,
         "canCheck": controller.updater.canCheckForUpdates,
         // A downloaded update holds Sparkle's session open; that is not a check.
         "checking": controller.updater.sessionInProgress && quietInstall == nil,
         "lastCheck": controller.updater.lastUpdateCheckDate?.timeIntervalSince1970 as Any? ?? NSNull(),
         "status": status, "error": errorMessage as Any? ?? NSNull()]
    }
    // Sparkle can retry a postponed termination without another willInstall
    // callback. Keep this armed while its already-approved update is pending.
    func requiresSafeTermination() -> Bool { installationRequested }
    func installationBlocked(_ message: String) {
        status = "blocked"; errorMessage = message; changed?()
    }
    func feedParameters(for updater: SPUUpdater, sendingSystemProfile: Bool) -> [[String: String]] {
        bloomUpdateFeedParameters(code: bloomDailyUpdateCode())
    }
    func allowedSystemProfileKeys(for updater: SPUUpdater) -> [String]? { [] }
    func updater(_ updater: SPUUpdater, didFindValidUpdate item: SUAppcastItem) {
        status = "update-available"; errorMessage = nil; changed?()
    }
    func updaterDidNotFindUpdate(_ updater: SPUUpdater, error: Error) {
        status = "up-to-date"; errorMessage = nil; changed?()
    }
    func updater(_ updater: SPUUpdater, willInstallUpdate item: SUAppcastItem) {
        installationRequested = true; installerArmed = true
    }
    // Downloaded in the background: keep Sparkle's install-now block for a quiet moment.
    // Returning true pauses further checks until it installs (now, or when the app quits).
    func updater(_ updater: SPUUpdater, willInstallUpdateOnQuit item: SUAppcastItem, immediateInstallationBlock immediateInstallHandler: @escaping () -> Void) -> Bool {
        quietInstall = immediateInstallHandler
        if waitingSince == nil { waitingSince = Date().timeIntervalSince1970; lastRefusal = nil; refusals = 0; blockingRule = nil }
        installNowItem?.isHidden = false
        status = "ready-to-install"; errorMessage = nil; changed?()
        return true
    }
    private func clearQuietInstall() { quietInstall = nil; waitingSince = nil; installerArmed = false; installNowItem?.isHidden = true }
    func updater(_ updater: SPUUpdater, didAbortWithError error: Error) {
        clearQuietInstall()
        if status != "blocked" { installationRequested = false }
        cancelledInstallation?()
        // By the error, never by the status before it: a failed check after an earlier
        // "no new update" is an error, not a stale "up to date".
        let failure = error as NSError
        let next = bloomStatusAfterError(domain: failure.domain, code: failure.code, current: status)
        if next != "blocked" {  // "blocked" keeps the safety check's explanation
            status = next
            errorMessage = next == "error" ? bloomUpdateErrorText(domain: failure.domain, code: failure.code) : nil
        }
        changed?()
    }
    func userDidCancelDownload(_ updater: SPUUpdater) {
        installationRequested = false; cancelledInstallation?()
        status = "idle"; errorMessage = nil; changed?()
    }
    func updater(_ updater: SPUUpdater, didFinishUpdateCycleFor updateCheck: SPUUpdateCheck, error: Error?) {
        if error != nil {
            clearQuietInstall()
            if status != "blocked" { installationRequested = false }
            cancelledInstallation?()
        }
        if status == "checking" {
            if let failure = error as NSError? {
                status = bloomStatusAfterError(domain: failure.domain, code: failure.code, current: status)
                errorMessage = status == "error" ? bloomUpdateErrorText(domain: failure.domain, code: failure.code) : nil
            } else { status = "idle" }
        }
        changed?()
    }
}
