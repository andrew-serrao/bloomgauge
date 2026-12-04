import AppKit
import WebKit
import os

// BEGIN menu bar panel policy (Foundation and CoreGraphics only, so a test can compile it directly).
/// The panel under the flower (1.62, Andrew Oct 16): the page /menubar.html on the loopback
/// collector (menubar.html, components/dashboard/menubar-panel.tsx) in a popover. The page talks to
/// the app through one message handler, and the app tells the page whenever the panel opens or
/// closes, so a closed panel makes no requests.
let bloomPanelHandlerName="bloomMenubar"
let bloomPanelPath="/menubar.html"
let bloomPanelWidth:CGFloat=340
/// The popover's height until the page reports its content, and the range it keeps to.
let bloomPanelFirstHeight:CGFloat=360
let bloomPanelHeightRange:ClosedRange<CGFloat>=120...640
/// Room kept below the menu bar for the popover's arrow and a margin on a short screen.
let bloomPanelScreenMargin:CGFloat=24
/// A click on the flower this soon after the panel closed is the click that closed it: a click
/// outside closes the panel (watchOutsideClicks), the flower's own included.
let bloomPanelReopenGap:TimeInterval=0.4

/// What the page can say: it is ready, open the dashboard, open the status menu, close the
/// panel, or how tall its content is (points). Anything else is nothing.
enum BloomPanelMessage:Equatable {
    case ready,open,menu,close
    case size(CGFloat)
    init?(_ value:Any?){
        guard let body=value as? [String:Any],let type=body["type"] as? String else{return nil}
        switch type {
        case "ready": self = .ready
        case "open": self = .open
        case "menu": self = .menu
        case "close": self = .close
        case "size":
            guard let height=(body["height"] as? NSNumber)?.doubleValue,height.isFinite,height>0 else{return nil}
            self = .size(CGFloat(height))
        default: return nil
        }
    }
}
/// The popover's height for the page's content height: within the range, and never taller than
/// the screen's usable height less the margin (nil: no screen to ask).
func bloomPanelHeight(_ content:CGFloat,screen:CGFloat?)->CGFloat {
    let lowest=bloomPanelHeightRange.lowerBound,highest=bloomPanelHeightRange.upperBound
    let ceiling=max(lowest,min(highest,(screen ?? highest+bloomPanelScreenMargin)-bloomPanelScreenMargin))
    return min(ceiling,max(lowest,content.rounded(.up)))
}
/// The page's address on the collector: loopback with a port only, no credentials or query.
func bloomPanelURL(_ base:URL?)->URL? {
    guard let base=base,base.scheme=="http",base.host=="127.0.0.1",base.port != nil,
          var parts=URLComponents(url:base,resolvingAgainstBaseURL:false) else{return nil}
    parts.user=nil;parts.password=nil;parts.path=bloomPanelPath;parts.query=nil;parts.fragment=nil
    return parts.url
}
/// Whether `url` is the panel's own page on the collector at `collector` (anything else is not
/// loaded in the panel, and a message from it is not heard).
func bloomPanelOwnsURL(_ url:URL?,collector:URL?)->Bool {
    guard let url=url,let page=bloomPanelURL(collector) else{return false}
    return url.scheme==page.scheme && url.host==page.host && url.port==page.port && url.path==page.path
}
/// What the page is told when the panel opens or closes (window.bloomPanel in menubar-panel.tsx).
/// Before the page has loaded there is nothing to tell, and the expression says nothing.
func bloomPanelVisibleScript(_ shown:Bool)->String {"window.bloomPanel&&window.bloomPanel.visible(\(shown))"}
/// What a click on the flower does: a right or control click opens the status menu, and so does
/// any click while there is no panel to show; otherwise the panel opens or closes. A click just
/// after a close is that close's own click (bloomPanelReopenGap).
enum BloomFlowerClick:Equatable {case menu,open,close,ignore}
func bloomFlowerClick(menu wanted:Bool,available:Bool,shown:Bool,sinceClose:TimeInterval)->BloomFlowerClick {
    if wanted || !available {return .menu}
    if shown {return .close}
    return sinceClose<bloomPanelReopenGap ? .ignore : .open
}
/// From macOS 27 one click on the flower can reach the app twice: by the button's action and by
/// the status item's expanded interface session (installFlowerSessions in App.swift). The route
/// that arrives first acts; the other, within a gap of it, is the same click. The action fires
/// when the button is let go, which a slow click does well after the session began, so the other
/// route gets the longer gap; the same route twice is two clicks unless it is this quick.
enum BloomFlowerRoute:Equatable {case action,session}
let bloomFlowerDuplicateGap:TimeInterval=0.5
let bloomFlowerOtherRouteGap:TimeInterval=1.5
func bloomFlowerDuplicate(sinceActed:TimeInterval,route:BloomFlowerRoute,actedBy:BloomFlowerRoute)->Bool {
    sinceActed >= 0 && sinceActed<(route == actedBy ? bloomFlowerDuplicateGap : bloomFlowerOtherRouteGap)
}
/// What the app does with one arriving click: the click that already acted, the status menu, the
/// panel opening or closing, or the click that closed the panel.
enum BloomFlowerStep:Equatable {case duplicate,menu,open,close,ignore}
func bloomFlowerStep(route:BloomFlowerRoute,actedBy:BloomFlowerRoute,sinceActed:TimeInterval,
                     menu:Bool,available:Bool,shown:Bool,sinceClose:TimeInterval)->BloomFlowerStep {
    if bloomFlowerDuplicate(sinceActed:sinceActed,route:route,actedBy:actedBy) {return .duplicate}
    switch bloomFlowerClick(menu:menu,available:available,shown:shown,sinceClose:sinceClose) {
    case .menu: return .menu
    case .open: return .open
    case .close: return .close
    case .ignore: return .ignore
    }
}
/// Whether the session a click began is still wanted once the click has been dealt with: when it
/// opened the panel, or when it is the second half of a click that did and the panel is on screen.
/// A session nothing holds open would leave the flower expanded to the system, and the next click
/// would only end it.
func bloomSessionWanted(step:BloomFlowerStep,shown:Bool)->Bool {
    switch step {
    case .open: return true
    case .duplicate: return shown
    case .menu,.close,.ignore: return false
    }
}
/// A session the system ends this soon after it began, or right after the app's own focus moved
/// (the dashboard became the key window), with the panel on screen, is the focus settling as the
/// panel opens, not the user leaving: the panel stays, and closes on the next click on the flower
/// or a click outside. On Andrew's Mac (Oct 16, macOS 27.0.1) the system orders the dashboard front
/// and key about half a second after every click and ends the session 0.54 to 0.66 s after it
/// began. So is a session that ends while the mouse is on the panel: a click on one of its controls
/// can activate the app, which moves the focus, and that is the user working in the panel. So is one
/// that ends while the panel is out for the rescue (`rescuing`): closing the popover for the rescue can
/// end the session, and that is not the user leaving.
let bloomSessionEarlyEndGap:TimeInterval=1.0
let bloomFocusSettleGap:TimeInterval=0.5
enum BloomSessionEnd:Equatable {case close,keep}
func bloomSessionEnd(shown:Bool,rescuing:Bool,sinceBegan:TimeInterval,sinceFocusMoved:TimeInterval,mouseOnPanel:Bool)->BloomSessionEnd {
    guard shown else{return .close}
    if rescuing{return .keep}
    if mouseOnPanel{return .keep}
    if sinceBegan >= 0 && sinceBegan<bloomSessionEarlyEndGap{return .keep}
    if sinceFocusMoved >= 0 && sinceFocusMoved<bloomFocusSettleGap{return .keep}
    return .close
}
/// Whether the mouse is on the panel's window (its frame, the arrow included).
func bloomMouseOnPanel(windowFrame:CGRect?,mouse:CGPoint)->Bool {
    guard let frame=windowFrame,!frame.isEmpty else{return false}
    return frame.contains(mouse)
}
/// A session's panel is not a transient popover (macOS 27 gives the key window to the dashboard half
/// a second after a click, and the transient popover closed itself right after), so it closes by the
/// app's own rules: while it is open the app listens for a click in any other app, and in any other
/// window of its own that can be the main one. The click that opened it is neither. (The listeners
/// run in both modes; a transient popover just closes at the same click.)
let bloomOutsideClickGrace:TimeInterval=0.4
func bloomOutsideClickCloses(sinceShown:TimeInterval)->Bool {sinceShown >= bloomOutsideClickGrace}
/// A click in the app's own windows: the dashboard closes the panel; the panel itself, the status
/// bar's windows (the flower's own click is the flower's to handle) and the menus and pop-ups the
/// system opens (none of them can be the main window) leave it open.
func bloomLocalClickCloses(sinceShown:TimeInterval,inPanel:Bool,mainCapable:Bool)->Bool {
    bloomOutsideClickCloses(sinceShown:sinceShown) && !inPanel && mainCapable
}
/// A request to reopen the app this soon after a click on the flower is not the user asking for
/// the window: that click wants the panel. The request can also arrive before the click reaches the
/// app, so a request with no click behind it yet waits this long for one before the window comes forward.
let bloomReopenQuietGap:TimeInterval=1.0
let bloomReopenSettleGap:TimeInterval=0.3
func bloomReopenFollowsFlower(sinceFlower:TimeInterval)->Bool {sinceFlower >= 0 && sinceFlower<bloomReopenQuietGap}
/// Whether a click landed in a status bar window: where there is more than one menu bar each
/// display draws its own flower, and the panel hangs from the one that was clicked. The event's
/// window counts only while it holds the mouse.
func bloomClickLandedIn(windowFrame:CGRect?,mouse:CGPoint)->Bool {
    guard let frame=windowFrame,!frame.isEmpty else{return false}
    return frame.insetBy(dx:-2,dy:-2).contains(mouse)
}
/// Another app's full-screen Space (Andrew, Oct 17, macOS 27.0.1): the panel opened as far as AppKit
/// could tell (shown, key, under the flower) and nothing was drawn. A window of an app with a Dock icon
/// is not drawn on another app's full-screen Space (Apple's developer forums); one of an accessory app
/// is, and a full-screen Space hides the Dock anyway. So a panel that is open and not on screen a moment
/// later (bloomPanelRescueCheckGap) is shown again with the app an accessory app for as long as it stays
/// open, after a wait that grows (bloomPanelRescueSettleGaps), and when no try is left the status menu
/// opens in its place.
let bloomPanelRescueCheckGap:TimeInterval=0.25
let bloomPanelRescueDoubtGap:TimeInterval=0.5
let bloomPanelRescueSettleGaps:[TimeInterval]=[0.2,0.8,2.0]
/// The wait before the panel is shown again, for the first, second, third try (how long the system takes to
/// treat the app as an accessory app is not known); nil: no try is left.
func bloomPanelRescueSettle(attempt:Int)->TimeInterval? {
    guard attempt >= 1,attempt <= bloomPanelRescueSettleGaps.count else{return nil}
    return bloomPanelRescueSettleGaps[attempt-1]
}
/// What a look at the panel's window says. Drawn: AppKit says some of it can be seen. Rescue: it is not
/// seen and not on the active Space either. Doubt: it is not seen yet the window says it is on the active
/// Space, which a panel that is drawn says for a moment (occlusion is worked out after it is ordered) and
/// one that is not drawn may say for good: one more look (bloomPanelRescueDoubtGap) before a rescue, which
/// costs the Dock icon. `everySpace`: the window was asked to join every Space, so it is "on" the active
/// one whatever is drawn and only being seen counts. `doubted`: the one more look has been had.
enum BloomPanelLook:Equatable {case drawn,doubt,rescue}
func bloomPanelLook(onActiveSpace:Bool,visible:Bool,everySpace:Bool,doubted:Bool)->BloomPanelLook {
    if visible{return .drawn}
    if everySpace || !onActiveSpace{return .rescue}
    return doubted ? .rescue : .doubt
}
/// The defaults key that turns the expanded interface session off (`defaults write`, NO): the
/// button's own action is then the only route. On by default; it does nothing before macOS 27.
let bloomPanelSessionsDefaultsKey="BloomPanelSessions"
// END menu bar panel policy.

/// One line in the unified log for each step of a click on the flower and of the panel it opens
/// (subsystem local.bloom.dashboard, category panel; read with `log show --last 10m --style compact
/// --predicate 'subsystem == "local.bloom.dashboard"'`). Flags, timings and who closed the panel:
/// nothing from the page, the account or other apps.
enum BloomPanelTrace {
    static let logger=Logger(subsystem:"local.bloom.dashboard",category:"panel")
    static func note(_ text:String){logger.notice("\(text,privacy:.public)")}
    static func seconds(_ s:TimeInterval)->String {s.isFinite ? String(format:"%.2f",s) : "never"}
    /// Where the window is drawn: on the active Space, any of it can be seen, its level and collection
    /// behavior (raw values), and the app's activation policy (0 regular, 1 accessory).
    static func screenState(_ w:NSWindow?)->String {
        guard let w=w else{return "none"}
        return "space=\(w.isOnActiveSpace) seen=\(w.occlusionState.contains(.visible)) level=\(w.level.rawValue) behavior=\(w.collectionBehavior.rawValue) policy=\(NSApp.activationPolicy().rawValue)"
    }
}
/// The status bar button inside a window (the flower that display draws), searched down the views.
func bloomStatusButton(in view:NSView?)->NSStatusBarButton? {
    guard let view=view else{return nil}
    if let button=view as? NSStatusBarButton {return button}
    for child in view.subviews {if let found=bloomStatusButton(in:child) {return found}}
    return nil
}

/// A message handler is held strongly by the web view that carries it: this one hands the page's
/// messages on without keeping the panel alive.
final class BloomPanelMessageProxy: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

/// A click on the panel acts at once, even while another app is in front.
final class BloomPanelWebView: WKWebView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// The flower's expanded interface delegate (macOS 27, NSStatusItemExpandedInterfaceDelegate): a
/// click on a status item without a menu begins a session, and the window under the item is meant
/// to follow it until the session ends. It answers to the two selectors AppKit documents and names
/// no type from the macOS 27 SDK, so the app builds against any SDK; it is handed to the status
/// item only on macOS 27 or later (App.swift installFlowerSessions).
final class BloomFlowerSessions: NSObject {
    let began: (NSObject) -> Void
    let ended: (Bool) -> Void
    init(began: @escaping (NSObject) -> Void, ended: @escaping (Bool) -> Void) {
        self.began = began
        self.ended = ended
        super.init()
    }
    @objc(statusItem:didBeginExpandedInterfaceSession:)
    func statusItem(_ statusItem: NSStatusItem, didBegin session: NSObject) { began(session) }
    @objc(statusItemDidEndExpandedInterfaceSession:animated:)
    func statusItemDidEndExpandedInterfaceSession(_ statusItem: NSStatusItem, animated: Bool) { ended(animated) }
    /// The delegate adopts the protocol by name when the running system has it, so AppKit finds it
    /// whether it asks the object to respond to the selectors or to conform to the protocol (the
    /// class names no macOS 27 type, and builds on any SDK). True when the protocol was found.
    @discardableResult
    static func adoptProtocol() -> Bool {
        guard let adopted = objc_getProtocol("NSStatusItemExpandedInterfaceDelegate") else { return false }
        _ = class_addProtocol(BloomFlowerSessions.self, adopted)
        return true
    }
}

/// The small window under the flower: a popover holding the panel page. Created on the first
/// click and kept; its page reads only while the popover is open (the app says so on every open
/// and close). Main thread only; never in the setup preview.
final class BloomMenuBarPanel: NSObject, NSPopoverDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    /// The collector's address (nil while it is down), and what the page's buttons ask of the app.
    /// `openMenu` is called with no panel left: the app opens the status menu under the flower from
    /// the next turn of the run loop (never from a main-queue block, which a chosen Quit would hang).
    let address: () -> URL?
    let openDashboard: () -> Void
    let openMenu: () -> Void
    /// Told each time the panel has closed (the app ends the status item's session, macOS 27).
    var didClose: (() -> Void)?
    /// The dashboard window's own data store: it holds the session cookie that lets the panel's
    /// requests act (the same cookie, the same saved theme).
    let dataStore: WKWebsiteDataStore
    let popover = NSPopover()
    var webView: WKWebView?
    /// The address the page was loaded from; a different one (the collector started again) loads it again.
    var loaded: URL?
    /// The height the page last asked for, kept for the next open.
    var height = bloomPanelFirstHeight
    /// When the panel last closed and opened (systemUptime), who asked for the close in progress
    /// (nil: the system, a click outside), and the flower it hangs from.
    var closedAt: TimeInterval = 0
    var shownAt: TimeInterval = 0
    var closeReason: String?
    weak var flower: NSStatusBarButton?
    /// A session's panel (macOS 27) can be open as far as AppKit can tell and not drawn: another app's
    /// full-screen Space (bloomPanelRescueSettle). How many times it has been shown again for the panel
    /// open now, a count of opens and closes (a step scheduled before the latest one does nothing),
    /// whether the panel is out between the close and the show again, the activation policy to go back
    /// to when the app became an accessory app for it, and what puts its window back as it was.
    var rescueAttempt = 0
    var rescueDoubted = false
    var rescueGeneration = 0
    var rescuing = false
    var policyBefore: NSApplication.ActivationPolicy?
    weak var raisedWindow: NSWindow?
    var undoWindow: (() -> Void)?
    /// Listen for a click in another app, and in the app's own other windows, while the panel is open
    /// (watchOutsideClicks).
    var outsideClick: Any?
    var insideClick: Any?
    init(dataStore: WKWebsiteDataStore, address: @escaping () -> URL?, openDashboard: @escaping () -> Void, openMenu: @escaping () -> Void) {
        self.dataStore = dataStore
        self.address = address
        self.openDashboard = openDashboard
        self.openMenu = openMenu
        super.init()
        popover.delegate = self
    }
    /// Open, which includes the moment it is out between a close and the show again (the rescue).
    var isShown: Bool { popover.isShown || rescuing }
    var sinceClose: TimeInterval { ProcessInfo.processInfo.systemUptime - closedAt }
    var popoverWindow: NSWindow? { popover.contentViewController?.view.window }

    /// The page's web view, made on first use.
    func pageView() -> WKWebView {
        if let view = webView { return view }
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = dataStore
        configuration.userContentController.add(BloomPanelMessageProxy(self), name: bloomPanelHandlerName)
        let view = BloomPanelWebView(frame: NSRect(x: 0, y: 0, width: bloomPanelWidth, height: height), configuration: configuration)
        view.autoresizingMask = [.width, .height]
        view.navigationDelegate = self
        view.setValue(false, forKey: "drawsBackground")
        let controller = NSViewController()
        controller.view = view
        popover.contentViewController = controller
        webView = view
        return view
    }

    /// Opens the panel under the flower and tells its page to read. False: there is nothing to
    /// show it with (no collector yet, or the flower is not on screen). `activating`: whether the
    /// app becomes the active one first, which keys (Escape) need to reach the page. A macOS 27
    /// session does not activate it: the system does that itself half a second later, and gives the
    /// key window to the dashboard. A transient popover closed itself about 0.1 s after that (Andrew's
    /// Mac, Oct 16: it flashed and went), so a session's panel closes only by the app's own rules (the
    /// flower, a click outside, its page, the collector stopping), refuses a close the system asks for
    /// (popoverShouldClose), and does not animate (a hint): isShown stayed true through an animated close
    /// (0.5 s there), so a click then found it open. Where the app activates first (before macOS 27) it
    /// is the usual transient popover, as before.
    @discardableResult
    func show(from button: NSStatusBarButton, activating: Bool) -> Bool {
        guard let page = bloomPanelURL(address()), button.window != nil else { return false }
        let view = pageView()
        if loaded != page {
            loaded = page
            view.load(URLRequest(url: page))
        }
        flower = button
        closeReason = nil
        rescueGeneration += 1
        rescueAttempt = 0
        rescueDoubted = false
        rescuing = false
        popover.contentSize = NSSize(width: bloomPanelWidth, height: bloomPanelHeight(height, screen: button.window?.screen?.visibleFrame.height))
        if activating { NSApp.activate(ignoringOtherApps: true) }
        popover.behavior = activating ? .transient : .applicationDefined
        popover.animates = activating
        shownAt = ProcessInfo.processInfo.systemUptime
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        BloomPanelTrace.note("panel shown=\(popover.isShown) activating=\(activating) \(BloomPanelTrace.screenState(popoverWindow))")
        // The popover did not appear (the flower is not where a popover can hang from): nothing to read
        // or to listen for, and the app opens the status menu instead.
        guard popover.isShown else { return false }
        view.window?.makeFirstResponder(view)
        tellPage(visible: true)
        watchOutsideClicks()
        // Lit like a menu bar item that is open, once the click that opened it has finished.
        DispatchQueue.main.async { [weak self] in
            guard let self = self, self.popover.isShown else { return }
            self.flower?.highlight(true)
        }
        // A session's panel may be open and not drawn (another app's full-screen Space): looked at once it has settled.
        if !activating { checkOnScreen(rescueGeneration) }
        return true
    }
    /// Closes the panel at once (the page stops reading); also while it is out for the rescue.
    func close() {
        guard popover.isShown || rescuing else { return }
        rescuing = false
        if popover.isShown { popover.close() }
        closed()
    }
    /// The same, with who asked for it, for the log.
    func close(because why: String) {
        guard popover.isShown || rescuing else { return }
        closeReason = why
        close()
    }
    /// The collector went away: the panel closes, and its page loads again on the next open.
    func reset() {
        close(because: "collector stopped")
        webView?.stopLoading()
        loaded = nil
    }
    func closed() {
        closedAt = ProcessInfo.processInfo.systemUptime
        closeReason = nil
        rescuing = false
        rescueGeneration += 1
        undoWindow?()
        undoWindow = nil
        raisedWindow = nil
        restoreActivationPolicy()
        stopWatchingOutsideClicks()
        flower?.highlight(false)
        tellPage(visible: false)
        didClose?()
    }

    // ---- A panel that is open and not on screen ----
    /// A moment after each show: is the panel drawn (bloomPanelLook)? If not, the app is made an accessory
    /// app and the panel is shown again, after a wait that grows (bloomPanelRescueSettle); when no try is
    /// left the status menu opens in its place. A window that says it is on the active Space and is not
    /// seen gets one more look first. The log says each answer.
    func checkOnScreen(_ generation: Int, gap: TimeInterval = bloomPanelRescueCheckGap) {
        later(gap, generation) { [weak self] in
            guard let self = self, self.popover.isShown, let window = self.popoverWindow else { return }
            let look = bloomPanelLook(onActiveSpace: window.isOnActiveSpace, visible: window.occlusionState.contains(.visible), everySpace: self.rescueAttempt > 0, doubted: self.rescueDoubted)
            BloomPanelTrace.note("panel look=\(look) after \(self.rescueAttempt) tries doubted=\(self.rescueDoubted): \(BloomPanelTrace.screenState(window))")
            switch look {
            case .drawn:
                return
            case .doubt:
                self.rescueDoubted = true
                self.checkOnScreen(generation, gap: bloomPanelRescueDoubtGap)
            case .rescue:
                self.rescueAttempt += 1
                guard let settle = bloomPanelRescueSettle(attempt: self.rescueAttempt) else {
                    BloomPanelTrace.note("rescue: the panel stays off screen, the status menu opens in its place")
                    self.close(because: "not on screen")
                    self.openMenu()
                    return
                }
                self.showAgain(after: settle, generation: generation)
            }
        }
    }
    /// Runs `work` after a wait, unless the panel has been opened or closed since `generation`.
    func later(_ seconds: TimeInterval, _ generation: Int, _ work: @escaping () -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in
            guard let self = self, self.rescueGeneration == generation else { return }
            work()
        }
    }
    /// The app is an accessory app for as long as the panel stays open (`closed` puts it back). The panel
    /// is out for the wait, then shown again under the same flower with its window asked to join every
    /// Space. The session the click began is left alone.
    func showAgain(after settle: TimeInterval, generation: Int) {
        // No flower to hang the panel from: closed for good and the menu asked for (it does nothing without a
        // flower either, popStatusMenu), as when the flower goes while the panel is out (below).
        guard let button = flower, button.window != nil else {
            close(because: "the flower is gone")
            openMenu()
            return
        }
        // Out first, so a close the policy change makes on its own finds the panel already out and open
        // as far as the app is concerned (popoverDidClose); then the policy.
        rescuing = true
        closeReason = "the rescue"
        if popover.isShown { popover.close() }
        if policyBefore == nil && NSApp.activationPolicy() != .accessory {
            policyBefore = NSApp.activationPolicy()
            _ = NSApp.setActivationPolicy(.accessory)
        }
        BloomPanelTrace.note("rescue \(rescueAttempt): the app is an accessory app (policy \(NSApp.activationPolicy().rawValue)) while the panel is open, shown again in \(BloomPanelTrace.seconds(settle))s")
        later(settle, generation) { [weak self] in
            guard let self = self else { return }
            self.rescuing = false
            self.closeReason = nil
            guard button.window != nil else {
                self.closed()
                self.openMenu()
                return
            }
            self.shownAt = ProcessInfo.processInfo.systemUptime
            self.popover.contentSize = NSSize(width: bloomPanelWidth, height: bloomPanelHeight(self.height, screen: button.window?.screen?.visibleFrame.height))
            self.popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            self.joinEverySpace(self.popoverWindow)
            BloomPanelTrace.note("panel shown again=\(self.popover.isShown) \(BloomPanelTrace.screenState(self.popoverWindow))")
            guard self.popover.isShown else {
                self.closed()
                self.openMenu()
                return
            }
            self.webView?.window?.makeFirstResponder(self.webView)
            self.tellPage(visible: true)
            self.checkOnScreen(generation)
        }
    }
    /// The popover's window asked to join every Space, full-screen ones too, above them: what Apple's
    /// DTS gives for a window over another app's full-screen Space, with the app an accessory app (the
    /// same four behaviors, set whole so none of the window's own stays beside them: some pairs exclude
    /// each other). Put back as it was when the panel closes; a window other than the one raised before
    /// (the popover may make a new one) is put back first.
    func joinEverySpace(_ window: NSWindow?) {
        guard let window = window else { return }
        if raisedWindow !== window {
            undoWindow?()
            let level = window.level
            let behavior = window.collectionBehavior
            raisedWindow = window
            undoWindow = { [weak window] in
                window?.level = level
                window?.collectionBehavior = behavior
            }
        }
        window.collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary, .stationary]
        window.level = .screenSaver
    }
    /// Back to the activation policy the app had before the rescue made it an accessory app.
    func restoreActivationPolicy() {
        guard let before = policyBefore else { return }
        policyBefore = nil
        _ = NSApp.setActivationPolicy(before)
        BloomPanelTrace.note("rescue over: the app is back to policy \(NSApp.activationPolicy().rawValue)")
    }
    /// While the panel is open, a click in any other app closes it (the menu bar's included), and so
    /// does a click in the app's own dashboard window. Only mouse-downs, which need no permission. The
    /// grace skips the click that opened the panel.
    func watchOutsideClicks() {
        guard outsideClick == nil else { return }
        outsideClick = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]) { [weak self] _ in
            guard let self = self, self.isShown,
                  bloomOutsideClickCloses(sinceShown: ProcessInfo.processInfo.systemUptime - self.shownAt) else { return }
            self.close(because: "click outside")
        }
        insideClick = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]) { [weak self] event in
            guard let self = self, self.isShown, let window = event.window,
                  bloomLocalClickCloses(sinceShown: ProcessInfo.processInfo.systemUptime - self.shownAt,
                                        inPanel: window === self.popoverWindow, mainCapable: window.canBecomeMain) else { return event }
            self.close(because: "click in the dashboard")
            return event
        }
    }
    func stopWatchingOutsideClicks() {
        if let monitor = outsideClick {
            NSEvent.removeMonitor(monitor)
            outsideClick = nil
        }
        if let monitor = insideClick {
            NSEvent.removeMonitor(monitor)
            insideClick = nil
        }
    }
    func tellPage(visible shown: Bool) {
        webView?.evaluateJavaScript(bloomPanelVisibleScript(shown), completionHandler: nil)
    }
    /// A page that cannot be had: the panel gives way to the status menu, as when there is no panel.
    func failed() {
        loaded = nil
        guard isShown else { return }
        close(because: "page failed")
        openMenu()
    }

    // ---- Popover ----
    /// Every close is stamped here, for the flower's click that can come right after it
    /// (bloomFlowerClick: the click that closed the panel), and a close that ends after the panel has
    /// been opened again must not tell the page it is hidden. A close the app did not ask for says
    /// "the system": a session's panel should not close that way (the log of Oct 16 showed a transient
    /// popover closing itself ~0.1 s after the dashboard took key); a transient one does, on a click outside.
    /// A close the system made says who, in the log.
    func popoverWillClose(_ notification: Notification) {
        closedAt = ProcessInfo.processInfo.systemUptime
        BloomPanelTrace.note("panel closing: \(closeReason ?? "the system") after \(BloomPanelTrace.seconds(closedAt - shownAt))s info=\(notification.userInfo.map{String(describing:$0)} ?? "none")")
    }
    /// The popover asks before a close that is not `close()` (that one does not ask): the app's own
    /// (the page's, with a reason) and a transient popover's are let through; a session's panel refuses
    /// the rest, since it closes by the app's rules, and the log says who asked.
    func popoverShouldClose(_ popover: NSPopover) -> Bool {
        let bySystem = closeReason == nil
        let refuse = bySystem && popover.behavior == .applicationDefined
        BloomPanelTrace.note("panel close asked: \(closeReason ?? "by the system") -> \(refuse ? "refused" : "allowed")")
        return !refuse
    }
    func popoverDidClose(_ notification: Notification) { if !popover.isShown && !rescuing { closed() } }

    // ---- The page's messages ----
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == bloomPanelHandlerName, message.webView === webView, message.frameInfo.isMainFrame,
              bloomPanelOwnsURL(message.frameInfo.request.url, collector: address()),
              let command = BloomPanelMessage(message.body) else { return }
        switch command {
        case .ready:
            tellPage(visible: isShown)
        case .open:
            close(because: "its page asked to open the dashboard")
            openDashboard()
        case .menu:
            // Once the panel has gone: the menu opens under the flower in its place.
            close(because: "its page asked for the menu")
            openMenu()
        case .close:
            closeReason = "its page asked to close"
            popover.performClose(nil)
        case .size(let content):
            height = bloomPanelHeight(content, screen: flower?.window?.screen?.visibleFrame.height)
            if popover.isShown { popover.contentSize = NSSize(width: bloomPanelWidth, height: height) }
        }
    }

    // ---- The web view ----
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(bloomPanelOwnsURL(navigationAction.request.url, collector: address()) ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { tellPage(visible: isShown) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { failed() }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { failed() }
    }
    /// The page's process stopped: load it again at once if the panel is open, else on the next open.
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        loaded = nil
        guard isShown, let page = bloomPanelURL(address()) else { return }
        loaded = page
        webView.load(URLRequest(url: page))
    }
}
