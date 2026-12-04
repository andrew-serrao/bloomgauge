import AppKit
import WebKit
import ServiceManagement
import UniformTypeIdentifiers
import UserNotifications

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler, NSWindowDelegate, NSMenuDelegate, NSMenuItemValidation {
    var window: NSWindow!
    var webView: WKWebView!
    var collector: Process?
    var pipe: Pipe?
    var message: NSTextField!
    var localURL: URL?
    var starting = true
    var statusItem: NSStatusItem?
    var quitting = false
    var restartTimes: [TimeInterval] = []
    /// What the collector said when another copy held its data folder (shown once retries end).
    var anotherCopyMessage: String?
    /// Quiet starts so far while another copy held the data folder (bloomAnotherCopyRetryDelay).
    var anotherCopyRetries = 0
    var diagnosticsSaveOpen = false
    /// This build's beta number ("Beta 45"), from its bundled release notes; nil for personal and source builds.
    lazy var betaNumber:Int? = bloomBetaNumber(
        notes:Bundle.main.url(forResource:"release-notes",withExtension:"json").flatMap{try? Data(contentsOf:$0)},
        version:Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String,
        channel:Bundle.main.object(forInfoDictionaryKey:"BloomReleaseChannel") as? String)
    /// The first close's note under the menu bar icon, while it shows.
    var closeNotice: NSPopover?
    var cachePermissionOpen = false
    var cachePermissionReceipts: [String:String] = [:]
    /// Add another Mac's share sheet, kept while it is on screen.
    var sharePicker: NSSharingServicePicker?
    var updates: BloomUpdates?
    /// Watching another Mac (setup's flow C, lib/setup-flow.ts): that Mac's own dashboard over
    /// Tailscale in this window, under a "Watching {name} · Change" bar. Kept as home.
    var peerView: WKWebView?
    var peerNavigation: BloomPeerNavigation?
    var watchBar: NSView?
    /// Where this copy runs from (Updates.swift bloomAppLocation): Sparkle can't update it from
    /// a disk image or a temporary copy.
    lazy var appLocation: BloomAppLocation = bloomAppLocation(
        path:Bundle.main.bundleURL.path,home:NSHomeDirectory(),
        readOnlyVolume:(try? Bundle.main.bundleURL.resourceValues(forKeys:[.volumeIsReadOnlyKey]))?.volumeIsReadOnly ?? false)
    var pendingTermination = false
    var updateAdmission: BloomUpdateAdmission?
    var terminationAttempt: UUID?
    var updateTermination = false
    // Quiet installs of automatically downloaded updates (see BloomQuietInstallPolicy).
    var launchUptime: TimeInterval = 0
    var quietTimer: Timer?
    var restartPollTimer: Timer?
    var quietProbeInFlight = false
    var quietRetryAt: TimeInterval = 0
    /// A quiet install that asked Sparkle to quit the app: when (systemUptime), whether it
    /// carries the automatic soft holds, and the probe's reservation it reuses (none when the
    /// collector was down). Only the first termination request within a few seconds counts
    /// as that install.
    var quietPending: (at: TimeInterval, automatic: Bool, probe: BloomQuietProbe?)?
    /// The termination in progress is a quiet install (never a person's Quit).
    var quietAttempt = false
    /// The waiting update's install was last started by the quiet path, not by a person.
    var quietIntent = false
    /// The phone's Install now arrived while a quiet probe was in flight: run it when the probe
    /// gives up (a quiet install that goes ahead makes it moot).
    var phoneInstallWanted = false
    /// A person's (or the phone's) Install Update Now asked Sparkle to install (systemUptime),
    /// until Sparkle asks to quit. Sparkle never asking: back to waiting, so it can be retried.
    var manualInstallAt: TimeInterval?
    /// A person quit while Sparkle's installer waited to relaunch: mark the relaunch to close.
    var quitRecordOnExit = false
    var relaunchFocusObserver: NSObjectProtocol?
    /// Guardian outside alarm (G7): why this quit happens, for the collector's last check-in.
    var quitReason="user"
    var lifecycleObservers:[NSObjectProtocol]=[]
    var admissionSend: BloomUpdateAdmission.Send {
        {[weak self] body,completion in
            guard let self=self else{completion(0,nil);return}
            self.updateAdmissionRequest(body,completion:completion)
        }
    }
    /// Releases a held quiet-install reservation so model changes are not blocked by it.
    func dropQuietProbe(){
        if let probe=quietPending?.probe {bloomReleaseQuietProbe(probe,send:admissionSend)}
        quietPending=nil
    }
    /// Sparkle's installer asks the app to quit with a quit Apple event sent by its Updater
    /// helper. Menu, Dock and logout quits come from elsewhere: those are a person's Quit.
    func sparkleQuitRequest()->Bool{
        guard let event=NSAppleEventManager.shared().currentAppleEvent,
              event.eventClass==AEEventClass(kCoreEventClass),event.eventID==AEEventID(kAEQuitApplication),
              let pid=event.attributeDescriptor(forKeyword:AEKeyword(keySenderPIDAttr))?.int32Value,pid>0,
              let sender=NSRunningApplication(processIdentifier:pid) else{return false}
        return sender.bundleIdentifier=="org.sparkle-project.Sparkle.Updater"
    }
    func endRelaunchFocusWatch(){
        if let observer=relaunchFocusObserver {NotificationCenter.default.removeObserver(observer);relaunchFocusObserver=nil}
    }
    /// Gives focus back to the app the person was using when a quiet install began.
    func handBackFocus(_ bundleIdentifier:String?){
        if let id=bundleIdentifier,id != Bundle.main.bundleIdentifier,
           let app=NSRunningApplication.runningApplications(withBundleIdentifier:id).first(where:{!$0.isTerminated}) {
            NSApp.yieldActivation(to:app)
            if app.activate(from:NSRunningApplication.current,options:[]) {return}
        }
        NSApp.deactivate()
    }
    #if BLOOM_UPDATE_TESTING
    // Only the separately compiled updater test app uses this. Its collector
    // stays in preview mode even after Sparkle relaunches without arguments.
    let setupPreview = true
    #else
    let setupPreview = ProcessInfo.processInfo.arguments.contains("--setup-preview")
    #endif
    let nativeToken = UUID().uuidString + UUID().uuidString
    // Sent only by this window, as an HttpOnly cookie: other local programs and
    // accounts can read the dashboard but cannot change anything.
    let sessionToken = UUID().uuidString + UUID().uuidString
    var reputationConnection: ReputationConnection?
    var notificationRelay: BloomNotificationRelay?
    /// A notification clicked before the local service was up: its screen opens with the first load.
    var pendingScreen: String?
    /// The menu bar glance (menubar_glance.py), from the notification relay's poll, and the
    /// polls in a row that came back without one.
    var glance: BloomGlance?
    var glanceMisses = 0
    /// The status menu's glance lines (the state in words, the pace) and the icon setting.
    var glanceTitleItem: NSMenuItem?
    var glancePaceItem: NSMenuItem?
    var glanceSeparator: NSMenuItem?
    var glanceToggleItem: NSMenuItem?
    /// Show Earnings on Icon, and the text beside the flower now (redrawn only when it changes).
    var earningsToggleItem: NSMenuItem?
    var shownEarnings: String?
    /// The status menu, and the panel under the flower (MenuBarPanel.swift). A click on the flower
    /// opens the panel; the menu opens on a right or control click, from the panel's ⋯, and while
    /// there is no panel to show (BloomGauge is still starting, or the setup preview).
    var statusMenu: NSMenu?
    var panel: BloomMenuBarPanel?
    /// macOS 27 (installFlowerSessions): the flower's expanded interface delegate, the session the
    /// last click began and when, and which route and when a click on the flower last acted (one
    /// click can arrive twice, by the button's action and by the session). `flowerSeenAt` is when
    /// any click last arrived, for the reopen request that can follow it. `focusMovedAt` is when the
    /// app last became active or the dashboard became the key window (a session that ends right after
    /// is that focus move, not the user leaving: bloomSessionEnd).
    var flowerSessions: BloomFlowerSessions?
    var flowerSession: NSObject?
    var flowerSessionAt: TimeInterval = 0
    var flowerActedAt: TimeInterval = 0
    var flowerActedBy: BloomFlowerRoute = .action
    var flowerSeenAt: TimeInterval = 0
    var focusMovedAt: TimeInterval = -.infinity
    /// What the icon draws now, so it is redrawn only when the badge or its name changes.
    var shownGlance: (icon:String,label:String)?
    /// Restart to Update in the status menu (its note and separator), while it is offered.
    var restartItem: NSMenuItem?
    var restartNoteItem: NSMenuItem?
    var restartSeparator: NSMenuItem?
    var shownRestartOffer=false
    /// Test my Mac in the status menu (beta 55; NotificationRelay.swift nudge menu policy): the
    /// item, its result line and separator, what it says, and the one test it is waiting on.
    var testMyMacItem: NSMenuItem?
    var testMyMacNoteItem: NSMenuItem?
    var testMyMacSeparator: NSMenuItem?
    var nudgeMenu: BloomNudgeMenu = .hidden
    var nudgeRequestId: String?
    var nudgePollTimer: Timer?
    /// Dock icon only while one of BloomGauge's windows is open or minimized (The.PhD, Dec 4 2026):
    /// macOS's Keep in Dock only applies once an app quits, so a regular app kept its icon after
    /// its window closed. With no window the app is an accessory (menu bar flower only); a window
    /// coming on screen (its occlusion changes) brings the icon back. While the panel's full-screen rescue holds the app
    /// as an accessory (MenuBarPanel.swift), the policy it restores is updated instead.
    var dockObservers:[NSObjectProtocol]=[]
    func syncDockIcon(){
        let open=NSApp.windows.contains{w in
            !(w is NSPanel) && w.styleMask.contains(.titled) && (w.isVisible || w.isMiniaturized)
        }
        let want:NSApplication.ActivationPolicy = open ? .regular : .accessory
        if let panel=panel, panel.policyBefore != nil { panel.policyBefore=want; return }
        guard NSApp.activationPolicy() != want else{return}
        _ = NSApp.setActivationPolicy(want)
        // Turning regular while a window is already key: activate again so the main menu shows.
        if want == .regular { NSApp.activate(ignoringOtherApps:true) }
    }
    func watchDockIcon(){
        let names:[Notification.Name]=[NSWindow.didChangeOcclusionStateNotification,NSWindow.willCloseNotification,NSWindow.didMiniaturizeNotification,NSWindow.didDeminiaturizeNotification]
        for name in names {
            // After the event settles: at willClose the window still counts as visible.
            dockObservers.append(NotificationCenter.default.addObserver(forName:name,object:nil,queue:.main){[weak self] _ in
                DispatchQueue.main.async{self?.syncDockIcon()}
            })
        }
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        watchDockIcon()
        // The dashboard's Appearance choice (System, Light or Dark), saved when the
        // page last reported it, so the window opens in the right colours.
        NSApp.appearance = bloomAppearanceName(UserDefaults.standard.string(forKey:appearanceDefaultsKey)).flatMap{NSAppearance(named:$0)}
        #if BLOOM_UPDATE_TESTING
        if Bundle.main.bundleIdentifier?.hasPrefix("local.bloom.dashboard.updater-test.") == true { updates = BloomUpdates() }
        #else
        if !setupPreview && !ProcessInfo.processInfo.arguments.contains("--disable-updates") && ProcessInfo.processInfo.environment["BLOOM_DISABLE_UPDATES"] != "1" && Bundle.main.object(forInfoDictionaryKey:"BloomReleaseChannel") as? String == "beta" {
            updates = BloomUpdates()
        }
        #endif
        launchUptime = ProcessInfo.processInfo.systemUptime
        updates?.changed = { [weak self] in self?.refreshRestartOffer();self?.publishUpdateStatus();self?.sendUpdateState() }
        updates?.cancelledInstallation = { [weak self] in self?.cancelUpdateTermination() }
        // A person's Install Update Now takes the ordinary path: safety check, and a
        // "postponed" alert if a model change is running.
        updates?.installNowRequested = { [weak self] in
            guard let self=self,!self.pendingTermination,!self.quitting else{return}
            self.quietIntent=false;self.dropQuietProbe()
            self.manualInstallAt=ProcessInfo.processInfo.systemUptime
            self.updates?.installQuietly()
        }
        if updates != nil {
            quietTimer = Timer.scheduledTimer(withTimeInterval:60,repeats:true){[weak self] _ in self?.quietInstallTick()}
        }
        // Restart BloomGauge from its page or the phone (1.60): the collector says when.
        if !setupPreview {
            restartPollTimer = Timer.scheduledTimer(withTimeInterval:5,repeats:true){[weak self] _ in self?.restartPoll()}
        }
        let menu = NSMenu()
        let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "About BloomGauge", action: #selector(about), keyEquivalent: "")
        if let updates = updates { updates.addMenuItems(to:appMenu) }
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle:"Open at Login",action:#selector(toggleLogin(_:)),keyEquivalent:"")
        appMenu.item(withTitle:"Open at Login")?.state = !setupPreview && SMAppService.mainApp.status == .enabled ? .on : .off
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle:"Hide BloomGauge",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        let hideOthers=appMenu.addItem(withTitle:"Hide Others",action:#selector(NSApplication.hideOtherApplications(_:)),keyEquivalent:"h")
        hideOthers.keyEquivalentModifierMask=[.command,.option]
        appMenu.addItem(withTitle:"Show All",action:#selector(NSApplication.unhideAllApplications(_:)),keyEquivalent:"")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit BloomGauge", action: #selector(confirmQuit(_:)), keyEquivalent: "q")
        let editItem = NSMenuItem(); menu.addItem(editItem); let edit = NSMenu(title:"Edit"); editItem.submenu=edit
        edit.addItem(withTitle:"Undo",action:Selector(("undo:")),keyEquivalent:"z")
        let redo=edit.addItem(withTitle:"Redo",action:Selector(("redo:")),keyEquivalent:"z");redo.keyEquivalentModifierMask=[.command,.shift]
        edit.addItem(.separator())
        edit.addItem(withTitle:"Cut",action:#selector(NSText.cut(_:)),keyEquivalent:"x")
        edit.addItem(withTitle:"Copy",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
        edit.addItem(withTitle:"Paste",action:#selector(NSText.paste(_:)),keyEquivalent:"v")
        edit.addItem(withTitle:"Select All",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
        let viewItem=NSMenuItem();menu.addItem(viewItem);let view=NSMenu(title:"View");viewItem.submenu=view
        view.addItem(withTitle:"Reload Dashboard",action:#selector(reload),keyEquivalent:"r")
        view.addItem(withTitle:"Zoom In",action:#selector(zoomIn),keyEquivalent:"+")
        view.addItem(withTitle:"Zoom Out",action:#selector(zoomOut),keyEquivalent:"-")
        view.addItem(withTitle:"Actual Size",action:#selector(zoomReset),keyEquivalent:"0")
        if !setupPreview {
            // ⌘T works from the main menu while BloomGauge is active (a status menu's shortcut would not).
            view.addItem(.separator())
            view.addItem(withTitle:bloomTestMyMacTitle,action:#selector(testMyMac),keyEquivalent:"t")
        }
        let windowItem=NSMenuItem();menu.addItem(windowItem);let windowMenu=NSMenu(title:"Window");windowItem.submenu=windowMenu
        windowMenu.addItem(withTitle:"Close Window",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        windowMenu.addItem(withTitle:"Open Dashboard",action:#selector(showDashboard),keyEquivalent:"")
        NSApp.windowsMenu=windowMenu
        let helpItem=NSMenuItem();menu.addItem(helpItem);let help=NSMenu(title:"Help");helpItem.submenu=help
        help.addItem(withTitle:"Help & Feedback…",action:#selector(openSupport),keyEquivalent:"")
        NSApp.mainMenu = menu
        statusItem=NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        statusItem?.button?.image=bloomMenuBarImage()
        let statusMenu=NSMenu()
        // The glance: the state in words (opens the dashboard) and one line of pace. Hidden
        // until the first poll brings one (never in the setup preview, which has no relay).
        glanceTitleItem=statusMenu.addItem(withTitle:"",action:#selector(showDashboard),keyEquivalent:"")
        glancePaceItem=statusMenu.addItem(withTitle:"",action:nil,keyEquivalent:"")
        let glanceLine=NSMenuItem.separator();statusMenu.addItem(glanceLine);glanceSeparator=glanceLine
        if !setupPreview {
            // Test my Mac (Slack, Oct 5: a shortcut to the nudge in the menu bar): the same one
            // request as Control → Now → Nudge key's button. Shown once the collector says
            // this is the Mac's own app; "Set up Test my Mac…" until a key is saved.
            testMyMacItem=statusMenu.addItem(withTitle:bloomTestMyMacTitle,action:#selector(testMyMac),keyEquivalent:"")
            testMyMacNoteItem=statusMenu.addItem(withTitle:"",action:nil,keyEquivalent:"")
            let testLine=NSMenuItem.separator();statusMenu.addItem(testLine);testMyMacSeparator=testLine
            for item in [testMyMacItem,testMyMacNoteItem,testMyMacSeparator] {item?.isHidden=true}
            statusMenu.delegate=self
        }
        if updates != nil {
            // Shown only while an update has waited a day or the local service is down.
            restartItem=statusMenu.addItem(withTitle:bloomRestartToUpdateTitle,action:#selector(restartToUpdate),keyEquivalent:"")
            restartNoteItem=statusMenu.addItem(withTitle:bloomRestartToUpdateNote,action:nil,keyEquivalent:"")
            let restartLine=NSMenuItem.separator();statusMenu.addItem(restartLine);restartSeparator=restartLine
            for item in [restartItem,restartNoteItem,restartSeparator] {item?.isHidden=true}
            // Sparkle can't update a copy run from the disk image or a temporary location.
            if bloomLocationReason(appLocation) != nil {
                statusMenu.addItem(withTitle:bloomLocationMenuTitle,action:#selector(showLocationNotice),keyEquivalent:"")
                statusMenu.addItem(.separator())
            }
        }
        statusMenu.addItem(withTitle:"Open BloomGauge",action:#selector(showDashboard),keyEquivalent:"")
        statusMenu.addItem(withTitle:"Monitoring continues when this window closes",action:nil,keyEquivalent:"")
        statusMenu.addItem(.separator())
        if !setupPreview {
            glanceToggleItem=statusMenu.addItem(withTitle:"Show Status on Icon",action:#selector(toggleGlanceIcon),keyEquivalent:"")
            earningsToggleItem=statusMenu.addItem(withTitle:"Show Earnings on Icon",action:#selector(toggleEarningsOnIcon),keyEquivalent:"")
            statusMenu.addItem(.separator())
        }
        statusMenu.addItem(withTitle:"Quit BloomGauge",action:#selector(confirmQuit(_:)),keyEquivalent:"")
        self.statusMenu=statusMenu
        UserDefaults.standard.register(defaults:[menuBarGlanceDefaultsKey:true])
        UserDefaults.standard.register(defaults:[menuBarEarningsDefaultsKey:true,bloomPanelSessionsDefaultsKey:true])
        // The setup preview has no panel: its flower opens the menu, as before.
        if setupPreview {statusItem?.menu=statusMenu} else {installFlowerClick();installFlowerSessions()}
        showGlance()
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1280,height:910),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        window.title=bloomWindowTitle(name:Bundle.main.object(forInfoDictionaryKey:"CFBundleDisplayName") as? String,
                                      version:Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String,
                                      beta:betaNumber)
        window.delegate=self
        window.isReleasedWhenClosed=false
        window.minSize=NSSize(width:700,height:540)
        window.setFrameAutosaveName("BloomDashboardMainWindow")
        // Matches the page background of each theme until the dashboard paints.
        window.backgroundColor=NSColor(name:nil){appearance in
            appearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua
                ? NSColor(calibratedRed:0.039,green:0.051,blue:0.071,alpha:1)
                : NSColor(calibratedRed:0.953,green:0.961,blue:0.973,alpha:1)
        }
        window.center()
        let configuration=WKWebViewConfiguration()
        // Dashboard preferences (layout, dismissed notices, graph style) persist across
        // launches in their own store: not the default store, which the Darkbloom
        // account view uses and Disconnect wipes. The per-launch session cookie is
        // replaced below before every load.
        configuration.websiteDataStore = WKWebsiteDataStore(forIdentifier:dashboardStoreID)
        configuration.userContentController.add(self,name:"bloomAccount")
        configuration.userContentController.add(self,name:"bloomDiagnostics")
        configuration.userContentController.add(self,name:"bloomUpdates")
        configuration.userContentController.add(self,name:"bloomAppearance")
        configuration.userContentController.add(self,name:"bloomSetup")
        configuration.userContentController.add(self,name:"bloomShare")
        configuration.userContentController.addUserScript(bloomTemperatureScript())
        webView=WKWebView(frame:window.contentView!.bounds,configuration:configuration)
        webView.autoresizingMask=[.width,.height]
        webView.navigationDelegate=self
        webView.setValue(false,forKey:"drawsBackground")
        window.contentView!.addSubview(webView)
        message=NSTextField(labelWithString:"Connecting to your Mac and Darkbloom…")
        message.textColor = .secondaryLabelColor;message.alignment = .center
        message.frame=NSRect(x:40,y:window.contentView!.bounds.midY,width:window.contentView!.bounds.width-80,height:60)
        message.autoresizingMask=[.width,.minYMargin,.maxYMargin]
        window.contentView!.addSubview(message)
        restoreWatchHome()
        // After a quiet update the window comes back the way it was, without taking focus.
        let saved=UserDefaults.standard.object(forKey:quietRelaunchDefaultsKey)
        let relaunch=bloomRelaunchWindow(saved,now:Date().timeIntervalSince1970)
        UserDefaults.standard.removeObject(forKey:quietRelaunchDefaultsKey)
        // The person quit while an update waited; Sparkle installed it and relaunched. Stay closed.
        if relaunch == .quit {DispatchQueue.main.async{NSApp.terminate(nil)};return}
        switch relaunch {
        case .hidden?: break
        case .back?: window.orderBack(nil)
        default: window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps:true)
        }
        // macOS activates a relaunched app, sometimes a moment after launch. Hand focus back
        // to what the person was using, once, within the first few seconds.
        if relaunch == .hidden || relaunch == .back {
            let front=bloomRelaunchFrontApp(saved)
            if NSApp.isActive {handBackFocus(front)}
            else {
                relaunchFocusObserver=NotificationCenter.default.addObserver(forName:NSApplication.didBecomeActiveNotification,object:nil,queue:.main){[weak self] _ in
                    self?.handBackFocus(front);self?.endRelaunchFocusWatch()
                }
                // Only the relaunch's own activation; a person opening the window later keeps it.
                DispatchQueue.main.asyncAfter(deadline:.now()+4){[weak self] in self?.endRelaunchFocusWatch()}
            }
        }
        // Set before launch finishes, so a click that launched the app still opens its screen.
        if !setupPreview {UNUserNotificationCenter.current().delegate=self}
        startCollector()
        if !setupPreview {observeLifecycle()}
        updates?.start()
        scheduleCheckAfterUpdate(quietRelaunch:relaunch != nil)
    }
    /// One background check a few minutes after BloomGauge restarts into a new version (a quiet
    /// install's relaunch, or any launch of a version other than the last one): the install may
    /// have been an old download (BloomQuietInstallPolicy.postUpdateCheck). Once per launch.
    func scheduleCheckAfterUpdate(quietRelaunch:Bool){
        guard updates != nil,!setupPreview else{return}
        let defaults=UserDefaults.standard
        let current=Bundle.main.object(forInfoDictionaryKey:"CFBundleVersion") as? String
        let previous=defaults.string(forKey:bloomLastLaunchedVersionKey)
        if let current=current {defaults.set(current,forKey:bloomLastLaunchedVersionKey)}
        let launched=Date()
        guard BloomQuietInstallPolicy.postUpdateCheck(previousVersion:previous,currentVersion:current,quietRelaunch:quietRelaunch,
                                                      lastEarlyCheck:defaults.object(forKey:bloomPostUpdateCheckKey) as? Double,
                                                      now:launched.timeIntervalSince1970) else{return}
        DispatchQueue.main.asyncAfter(deadline:.now()+BloomQuietInstallPolicy.postUpdateCheckDelay){[weak self] in
            guard let self=self,!self.quitting,!self.pendingTermination,let updates=self.updates else{return}
            if updates.checkAfterUpdate(launched:launched) {
                UserDefaults.standard.set(Date().timeIntervalSince1970,forKey:bloomPostUpdateCheckKey)
            }
        }
    }
    /// Once a minute while a downloaded update waits: install it if this is a quiet moment
    /// and the collector confirms nothing is switching, warming or on a trial. While the
    /// collector is down there is nothing to confirm: the same quiet moment is enough.
    /// After a day (BloomQuietInstallPolicy.capped) any moment the collector's hard holds allow.
    func quietInstallTick(){
        refreshRestartOffer()  // a day may have passed, or the collector stopped
        // Sparkle never asked to quit after the last attempt (installer failure): start over.
        if let pending=quietPending,!pendingTermination,ProcessInfo.processInfo.systemUptime-pending.at>20 {
            postponeQuietInstall();updates?.quietRefused("installer-silent")
        }
        // The same for Install Update Now (the menu, Restart to Update, the phone).
        if let at=manualInstallAt,!pendingTermination,!quitting,ProcessInfo.processInfo.systemUptime-at>20 {
            manualInstallAt=nil
            if updates?.installing==true {updates?.quietInstallPostponed()}
        }
        guard let updates=updates,updates.waitingSince != nil else{return}
        let now=Date().timeIntervalSince1970
        updates.waitingClockWentBack(now:now)
        guard let since=updates.waitingSince else{return}
        let waiting=now-since
        let busy=quietPending != nil || pendingTermination || quitting || quietProbeInFlight
        let sheetOpen=cachePermissionOpen || diagnosticsSaveOpen
        let sinceLaunch=ProcessInfo.processInfo.systemUptime-launchUptime
        let idle=CGEventSource.secondsSinceLastEventType(.combinedSessionState,eventType:CGEventType(rawValue:~0)!)
        // Once a minute while it waits, the collector hears what holds it (problem reports),
        // and its reply carries the phone's Install now, if one was asked for.
        updates.blockingRule=BloomQuietInstallPolicy.rule(busy:busy,sheetOpen:sheetOpen,waiting:waiting,sinceLaunch:sinceLaunch,userIdle:idle)
        sendUpdateState()
        let step=BloomQuietInstallPolicy.step(automatic:updates.automaticUpdates,updateWaiting:updates.quietInstallWaiting,
                                              busy:busy,
                                              sheetOpen:BloomQuietInstallPolicy.sheetBlocks(sheetOpen:sheetOpen,waiting:waiting),
                                              collectorRunning:collector?.isRunning==true)
        guard step != .wait else{return}
        guard now>=quietRetryAt else{return}
        guard BloomQuietInstallPolicy.due(waiting:waiting,sinceLaunch:sinceLaunch,userIdle:idle) else{return}
        // Waited a day with a sheet open: close it as if Cancel was pressed (nothing is changed
        // or saved), and install at the next tick.
        if sheetOpen {closeSheetForUpdate();return}
        // (If the cache permission's alert is already gone, its administrator step is about to
        // run on the main thread: nothing is closed, and the next tick looks again.)
        let automatic=BloomQuietInstallPolicy.automatic(waiting:waiting)
        if step == .direct {
            // No collector, so no reservation to take or hand over. If it comes back before
            // Sparkle asks to quit, that quit still gets the collector's safety check.
            beginQuietInstall(automatic:automatic,probe:nil)
            return
        }
        let send:BloomUpdateAdmission.Send={[weak self] body,completion in
            guard let self=self else{completion(0,nil);return}
            self.updateAdmissionRequest(body,completion:completion)
        }
        quietProbeInFlight=true
        bloomProbeQuietInstall(send:send,automatic:automatic){[weak self] probe,refusal in
            guard let self=self else{if let probe=probe{bloomReleaseQuietProbe(probe,send:send)};return}
            self.quietProbeInFlight=false
            guard let probe=probe else{
                self.quietRetryAt=Date().timeIntervalSince1970+BloomQuietInstallPolicy.retrySeconds
                self.updates?.quietRefused(refusal ?? "other");self.phoneInstallAfterProbe();return
            }
            guard !self.pendingTermination,!self.quitting,self.updates?.automaticUpdates==true,self.updates?.quietInstallWaiting==true else{
                bloomReleaseQuietProbe(probe,send:send)
                self.quietRetryAt=Date().timeIntervalSince1970+BloomQuietInstallPolicy.retrySeconds
                self.phoneInstallAfterProbe();return
            }
            // The probe's reservation stays held (about a minute at most), so no model work
            // can start between here and the collector stopping.
            self.beginQuietInstall(automatic:automatic,probe:probe)
        }
    }
    /// Starts a quiet install: the window comes back as it is now, and Sparkle is asked to
    /// install and relaunch.
    func beginQuietInstall(automatic:Bool,probe:BloomQuietProbe?){
        phoneInstallWanted=false
        UserDefaults.standard.set(bloomQuietRelaunchRecord(windowVisible:window.isVisible && !NSApp.isHidden,
                                                           appActive:NSApp.isActive,now:Date().timeIntervalSince1970,
                                                           frontApp:NSWorkspace.shared.frontmostApplication?.bundleIdentifier),
                                  forKey:quietRelaunchDefaultsKey)
        quietPending=(ProcessInfo.processInfo.systemUptime,automatic,probe)
        quietIntent=true
        updates?.installQuietly()
    }
    /// Restart to Update is offered (BloomQuietInstallPolicy.offerRestart).
    func restartOffer()->Bool{
        guard let updates=updates else{return false}
        let waiting=updates.waitingSince.map{Date().timeIntervalSince1970-$0} ?? 0
        return BloomQuietInstallPolicy.offerRestart(updateWaiting:updates.quietInstallWaiting,waiting:waiting,
                                                    collectorRunning:collector?.isRunning==true,
                                                    busy:pendingTermination || quitting || quietPending != nil || updates.installing)
    }
    /// Shows or hides Restart to Update in the status menu; the dashboard hears when it changes.
    func refreshRestartOffer(){
        let offer=restartOffer()
        for item in [restartItem,restartNoteItem,restartSeparator] {item?.isHidden = !offer}
        guard offer != shownRestartOffer else{return}
        shownRestartOffer=offer;publishUpdateStatus()
    }
    /// Restart to Update: Install Update Now, with its usual safety check.
    @objc func restartToUpdate(){updates?.installNow(nil)}
    /// Move BloomGauge to Applications…: why updates can't install from here, and the steps.
    /// Nothing else changes or waits for it.
    @objc func showLocationNotice(){
        guard let text=bloomLocationText(appLocation) else{return}
        showDashboard()
        let alert=NSAlert();alert.messageText=bloomLocationTitle;alert.informativeText=text
        alert.addButton(withTitle:"OK");alert.addButton(withTitle:"Open Applications Folder")
        alert.beginSheetModal(for:window){response in
            if response == .alertSecondButtonReturn {NSWorkspace.shared.open(URL(fileURLWithPath:"/Applications",isDirectory:true))}
        }
    }
    /// After a downloaded update has waited a day: the window's sheet (cache permission alert or
    /// the diagnostics save panel) ends as Cancel, so its own handler says "cancelled" and clears
    /// cachePermissionOpen or diagnosticsSaveOpen. Never during the cache permission's
    /// administrator step: that runs on the main thread after its alert has already closed.
    func closeSheetForUpdate(){
        guard let sheet=window.attachedSheet else{return}
        if let panel=sheet as? NSSavePanel {panel.cancel(nil)} else {window.endSheet(sheet,returnCode:.cancel)}
    }
    /// A quiet attempt that could not finish: no alert, try again later, normal launch next time.
    func postponeQuietInstall(){
        dropQuietProbe();quietAttempt=false
        UserDefaults.standard.removeObject(forKey:quietRelaunchDefaultsKey)
        quietRetryAt=Date().timeIntervalSince1970+BloomQuietInstallPolicy.retrySeconds
        updates?.quietInstallPostponed()
    }
    func startCollector(){
        guard let resources=Bundle.main.resourceURL else { fail("App resources are missing.");return }
        // App-managed history belongs outside Documents. Do not probe the old
        // location at startup: migration is an explicit, one-time install step.
        let files=FileManager.default
        guard let support=files.urls(for:.applicationSupportDirectory,in:.userDomainMask).first else { fail("Could not locate app storage.");return }
        let dataName=Bundle.main.object(forInfoDictionaryKey:"BloomDataDirectory") as? String ?? "Bloom Dashboard"
        #if BLOOM_UPDATE_TESTING
        let dataDirectory=files.temporaryDirectory.appendingPathComponent("bloom-update-test-\(Bundle.main.bundleIdentifier ?? "isolated")",isDirectory:true)
        #else
        let dataDirectory=setupPreview ? files.temporaryDirectory.appendingPathComponent("bloom-setup-preview-\(ProcessInfo.processInfo.processIdentifier)",isDirectory:true) : support.appendingPathComponent(dataName,isDirectory:true)
        #endif
        do { try files.createDirectory(at:dataDirectory,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700]) }
        catch { fail("Could not open BloomGauge's saved data: \(error.localizedDescription)");return }
        let process=Process();collector=process
        let python=resources.appendingPathComponent("python/bin/python3")
        guard files.isExecutableFile(atPath:python.path) else{fail("BloomGauge’s bundled runtime is missing. Reinstall the application; no separate Python installation is required.");return}
        process.executableURL=python
        process.arguments=["-I","-B","-u",resources.appendingPathComponent("runtime-entry.py").path,"--port",setupPreview ? "0":"8765","--remote-port",setupPreview ? "0":"8766","--static",resources.appendingPathComponent("web").path,"--data",dataDirectory.appendingPathComponent("history.sqlite3").path]
        if setupPreview{process.arguments?.append("--setup-preview")}
        process.currentDirectoryURL=dataDirectory
        process.environment=ProcessInfo.processInfo.environment.filter{!$0.key.hasPrefix("PYTHON") && !$0.key.hasPrefix("DYLD_")}.merging(["BLOOM_NATIVE_TOKEN":nativeToken,"BLOOM_SESSION_TOKEN":sessionToken,"PYTHONDONTWRITEBYTECODE":"1","SSL_CERT_FILE":resources.appendingPathComponent("push_vendor/certifi/cacert.pem").path]) { _, value in value }
        let output=Pipe();pipe=output;process.standardOutput=output
        process.standardError=FileHandle.nullDevice
        anotherCopyMessage=nil
        process.terminationHandler={ [weak self] stopped in let status=bloomExitStatus(stopped);DispatchQueue.main.async { self?.collectorStopped(status) } }
        do{ try process.run() }catch{fail("Could not start the local collector: \(error.localizedDescription)");return}
        DispatchQueue.global().async { [weak self] in
            var bytes=Data()
            while bytes.count<4096{let next=output.fileHandleForReading.readData(ofLength:1);if next.isEmpty || next==Data([10]){break};bytes.append(next)}
            let start=bloomCollectorStart(bytes)
            if case .anotherCopy(let pid)=start {
                // It exits with bloomAnotherCopyExit next; collectorStopped retries quietly, then shows this.
                DispatchQueue.main.async {self?.anotherCopyMessage=bloomAnotherCopyMessage(pid)}
                return
            }
            guard case .url(let url)=start else {DispatchQueue.main.async { self?.fail("The local collector could not start.") };return}
            DispatchQueue.main.async {
                guard let self=self else{return}
                self.localURL=url;self.anotherCopyRetries=0
                self.sendUpdateState()  // a fresh collector has no copy of it yet
                self.refreshRestartOffer()
                if !self.setupPreview{
                    self.reputationConnection=ReputationConnection(baseURL:url,token:self.nativeToken);self.reputationConnection?.restore()
                    self.startNotificationRelay()
                }
                print("BloomGauge: \(url.absoluteString)");fflush(stdout)
                guard let cookie=bloomSessionCookie(url:url,token:self.sessionToken) else{self.fail("The local collector could not start.");return}
                self.webView.configuration.websiteDataStore.httpCookieStore.setCookie(cookie){[weak self] in
                    guard let self=self else{return}
                    let screen=self.pendingScreen.flatMap{bloomScreenURL(url,$0)};self.pendingScreen=nil
                    self.webView.load(URLRequest(url:screen ?? url))
                }
            }
        }
    }
    func fail(_ text:String){message.stringValue=text;message.isHidden=false}
    func collectorStopped(_ status:Int32){
        guard !quitting else{return}
        reputationConnection?.refreshTimer?.invalidate()
        reputationConnection?.accountView?.stopLoading()
        reputationConnection?.accountWindow?.orderOut(nil);reputationConnection=nil
        syncDockIcon()
        notificationRelay?.stop();notificationRelay=nil
        glance=nil;glanceMisses=0;showGlance()  // no collector, no glance: the plain flower
        panel?.reset()  // its page belongs to the collector that stopped
        refreshRestartOffer()  // an update waiting can install from the status menu now
        // Another copy holds the data folder. One that is just quitting (the version an update
        // replaced) lets go within seconds: start again quietly for about a minute, then say so.
        if status==bloomAnotherCopyExit {
            if let delay=bloomAnotherCopyRetryDelay(anotherCopyRetries){
                anotherCopyRetries+=1
                DispatchQueue.main.asyncAfter(deadline:.now()+delay){[weak self] in
                    guard let self=self,!self.quitting else{return};self.startCollector()
                }
                return
            }
            anotherCopyRetries=0
            fail(anotherCopyMessage ?? bloomAnotherCopyMessage(nil));showDashboard();return
        }
        let now=ProcessInfo.processInfo.systemUptime
        restartTimes=restartTimes.filter{now-$0<300}
        guard restartTimes.count<3 else{fail("BloomGauge could not keep its local service running. Quit BloomGauge and open it again. If this keeps happening, choose Help & Feedback in the Help menu. Your saved history is intact.");showDashboard();return}
        restartTimes.append(now)
        fail("Reconnecting to BloomGauge’s local service…")
        DispatchQueue.main.asyncAfter(deadline:.now()+Double(restartTimes.count*3)){[weak self] in
            guard let self=self,!self.quitting else{return};self.startCollector()
        }
    }
    @objc func showDashboard(){window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)}
    /// Mac notifications queued by the collector (never in setup preview).
    func startNotificationRelay(){
        notificationRelay?.stop()
        guard !setupPreview,!quitting else{notificationRelay=nil;return}
        notificationRelay=BloomNotificationRelay(send:{[weak self] body,completion in
            guard let self=self else{completion(0,nil);return}
            self.nativeRequest("/api/notifications/native",action:"notifications",body:body,limit:65536,completion:completion)
        })
        notificationRelay?.glance={[weak self] reply in self?.receiveGlance(reply)}
        notificationRelay?.start()
        // Test my Mac's words from the start, so View → Test my Mac ⌘T acts before the status
        // menu was ever opened (adversary, Oct 6: it began hidden and opened the section instead).
        refreshTestMyMac()
    }
    /// One relay poll's glance (nil when the poll failed): it replaces the last one, or the last
    /// one stays for a few missed polls before the icon goes back to the plain flower.
    func receiveGlance(_ reply:Any?){
        (glance,glanceMisses)=bloomNextGlance(glance,misses:glanceMisses,reply:reply)
        showGlance()
    }
    /// The glance on screen: its badge on the menu bar icon (unless turned off), its words in the
    /// status menu, and the icon's spoken name and tooltip. Main thread only.
    func showGlance(){
        let enabled=UserDefaults.standard.bool(forKey:menuBarGlanceDefaultsKey)
        let earningsOn=UserDefaults.standard.bool(forKey:menuBarEarningsDefaultsKey)
        glanceToggleItem?.state = enabled ? .on : .off
        earningsToggleItem?.state = earningsOn ? .on : .off
        glanceTitleItem?.title=glance?.title ?? "";glanceTitleItem?.isHidden = glance==nil
        glancePaceItem?.title=glance?.pace ?? "";glancePaceItem?.isHidden = glance?.pace==nil
        glanceSeparator?.isHidden = glance==nil
        guard let button=statusItem?.button else{return}
        button.toolTip=bloomGlanceToolTip(glance)
        let icon=bloomGlanceIcon(glance,enabled:enabled),label=bloomGlanceLabel(glance)
        showEarnings(bloomGlanceEarnings(glance,enabled:earningsOn),label:label,on:button)
        guard shownGlance?.icon != icon || shownGlance?.label != label else{return}
        shownGlance=(icon,label)
        // Always the template image, untinted: macOS draws it natively in light and dark menu
        // bars, and the badge's shape alone carries the state.
        button.image=bloomMenuBarImage(badge:BloomMenuBarBadge(rawValue:icon) ?? .plain,description:label)
    }
    /// Show Status on Icon: off keeps the plain flower; the menu still says the state.
    @objc func toggleGlanceIcon(){
        guard !setupPreview else{return}
        UserDefaults.standard.set(!UserDefaults.standard.bool(forKey:menuBarGlanceDefaultsKey),forKey:menuBarGlanceDefaultsKey)
        showGlance()
    }
    /// Show Earnings on Icon: off keeps the flower alone; the panel still shows the figure.
    @objc func toggleEarningsOnIcon(){
        guard !setupPreview else{return}
        UserDefaults.standard.set(!UserDefaults.standard.bool(forKey:menuBarEarningsDefaultsKey),forKey:menuBarEarningsDefaultsKey)
        showGlance()
    }
    /// Today's earnings as the flower's text, redrawn only when they change. The digits are
    /// monospaced, so the icon does not shift as they tick. Off or unknown: the flower alone.
    func showEarnings(_ text:String?,label:String,on button:NSStatusBarButton){
        button.setAccessibilityLabel(bloomGlanceEarningsLabel(label,earnings:text))
        guard shownEarnings != text else{return}
        shownEarnings=text
        button.title=text ?? ""
        button.font=NSFont.monospacedDigitSystemFont(ofSize:NSFont.menuBarFont(ofSize:0).pointSize,weight:.regular)
        button.imagePosition = text == nil ? .imageOnly : .imageLeft
    }
    // ---- The flower's click (the panel under it, MenuBarPanel.swift) ---------------------------
    /// The flower's own click: it opens the panel. A right or control click opens the status menu.
    func installFlowerClick(){
        guard let button=statusItem?.button else{return}
        button.target=self
        button.action=#selector(flowerClicked)
        _=button.sendAction(on:[.leftMouseUp,.rightMouseUp])
    }
    /// From macOS 27 a click on a status item without a menu also begins an "expanded interface
    /// session", and AppKit expects the window under the item to follow it (the flower lit while it
    /// is open, a second click closing it, keys going to it). The delegate is handed over by name, so
    /// the app builds against any SDK and does nothing before macOS 27; BloomPanelSessions off
    /// (defaults write) leaves the button's own action as the only route.
    func installFlowerSessions(){
        guard let item=statusItem,UserDefaults.standard.bool(forKey:bloomPanelSessionsDefaultsKey),
              ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion:27,minorVersion:0,patchVersion:0)),
              item.responds(to:NSSelectorFromString("setExpandedInterfaceDelegate:")) else{return}
        let sessions=BloomFlowerSessions(began:{[weak self] session in self?.flowerSessionBegan(session)},
                                         ended:{[weak self] animated in self?.flowerSessionEnded(animated:animated)})
        flowerSessions=sessions
        let adopted=BloomFlowerSessions.adoptProtocol()
        item.setValue(sessions,forKey:"expandedInterfaceDelegate")
        let held=item.responds(to:NSSelectorFromString("expandedInterfaceDelegate")) && (item.value(forKey:"expandedInterfaceDelegate") as AnyObject?) === sessions
        BloomPanelTrace.note("sessions installed: protocol found=\(adopted) delegate held=\(held)")
    }
    @objc func flowerClicked(_ sender:Any?){flowerClick(route:.action)}
    /// A session began (macOS 27): the system counts this as a click on the flower.
    func flowerSessionBegan(_ session:NSObject){
        flowerSession=session
        flowerSessionAt=ProcessInfo.processInfo.systemUptime
        flowerClick(route:.session)
    }
    /// The system ended the session: the user clicked away or on the flower, or the focus moved. An end
    /// just after the session began or after the app's own focus moved (the system orders the dashboard
    /// front about half a second after a click), or while the mouse is on the panel (a click on one of
    /// its controls can activate the app), with the panel open, is the focus settling, and the panel
    /// stays (bloomSessionEnd); a click on the flower or outside then closes it
    /// (BloomMenuBarPanel.watchOutsideClicks).
    func flowerSessionEnded(animated:Bool){
        let now=ProcessInfo.processInfo.systemUptime
        let since=now-flowerSessionAt
        let shown=panel?.isShown == true
        let rescuing=panel?.rescuing == true
        let onPanel=bloomMouseOnPanel(windowFrame:panel?.popoverWindow?.frame,mouse:NSEvent.mouseLocation)
        flowerSession=nil
        let end=bloomSessionEnd(shown:shown,rescuing:rescuing,sinceBegan:since,sinceFocusMoved:now-focusMovedAt,mouseOnPanel:onPanel)
        BloomPanelTrace.note("session ended animated=\(animated) after \(BloomPanelTrace.seconds(since))s focusMoved \(BloomPanelTrace.seconds(now-focusMovedAt))s ago panelShown=\(shown) rescuing=\(rescuing) mouseOnPanel=\(onPanel) appActive=\(NSApp.isActive) -> \(end == .keep ? "panel kept" : "panel closed")")
        if end == .close {panel?.close(because:"the system ended the session")}
    }
    /// Both routes end here, and the first to arrive acts (bloomFlowerStep).
    func flowerClick(route:BloomFlowerRoute){
        guard let home=statusItem?.button else{return}
        let now=ProcessInfo.processInfo.systemUptime
        flowerSeenAt=now
        let event=NSApp.currentEvent
        let wantsMenu=event?.type == .rightMouseUp || event?.type == .rightMouseDown || event?.modifierFlags.contains(.control) == true
        let available = !quitting && collector?.isRunning == true && bloomPanelURL(localURL) != nil
        let step=bloomFlowerStep(route:route,actedBy:flowerActedBy,sinceActed:now-flowerActedAt,menu:wantsMenu,available:available,
                                 shown:panel?.isShown == true,sinceClose:panel?.sinceClose ?? .infinity)
        BloomPanelTrace.note("click by \(route) -> \(step); panelShown=\(panel?.isShown == true) sinceClose=\(BloomPanelTrace.seconds(panel?.sinceClose ?? .infinity)) sinceActed=\(BloomPanelTrace.seconds(now-flowerActedAt)) appActive=\(NSApp.isActive)")
        switch step {
        case .duplicate: break
        case .menu: flowerActedAt=now;flowerActedBy=route;panel?.close(because:"the status menu opened");endFlowerSession();showStatusMenu()
        case .close: flowerActedAt=now;flowerActedBy=route;panel?.close(because:"a click on the flower")
        // The click that is ignored (the one that closed the panel) is not an action either.
        case .ignore: break
        case .open:
            flowerActedAt=now;flowerActedBy=route
            let shown=panel ?? makePanel()
            // The flower that was clicked: with more than one menu bar each display draws its own.
            // A macOS 27 session keeps the focus of the window it shows, and activating the app moves
            // it, which ends the session at once (the panel closed as it opened): no activation then.
            // No panel to show (it refuses, or the flower is off screen): the status menu, as before.
            if !shown.show(from:clickedFlower(event) ?? home,activating:flowerSessions == nil) {endFlowerSession();showStatusMenu()}
        }
        // A session no panel holds open would leave the flower expanded: the next click would only end it.
        if route == .session && !bloomSessionWanted(step:step,shown:panel?.isShown == true) {endFlowerSession()}
    }
    /// The flower the click landed on: the window that holds the mouse and carries a status button,
    /// found among the event's window and the app's windows (the event may be missing when a session
    /// begins). Nil when none does, and the item's own flower is used.
    func clickedFlower(_ event:NSEvent?)->NSStatusBarButton? {
        let mouse=NSEvent.mouseLocation
        for window in [event?.window].compactMap({$0})+NSApp.windows where bloomClickLandedIn(windowFrame:window.frame,mouse:mouse) {
            if let button=bloomStatusButton(in:window.contentView) {return button}
        }
        return nil
    }
    /// Ends the session the last click began (macOS 27), once the panel is gone. A turn of the run loop
    /// later: this can be called from inside the callback that began the session, while the system is
    /// still finishing the begin, and a cancel then may be lost (the flower would stay expanded to the
    /// system and the next click would only end it). Only the session the app still holds is cancelled.
    func endFlowerSession(){
        guard let session=flowerSession else{return}
        DispatchQueue.main.async{[weak self] in
            guard let self=self,self.flowerSession === session else{return}
            self.flowerSession=nil
            let cancel=NSSelectorFromString("cancel")
            BloomPanelTrace.note("session cancelled by the app (understood=\(session.responds(to:cancel)))")
            if session.responds(to:cancel){_=session.perform(cancel)}
        }
    }
    // ---- Focus moves (bloomSessionEnd) -----------------------------------------------------------
    /// A focus move is the app becoming active or the dashboard becoming key; leaving is no move.
    func applicationDidBecomeActive(_ notification:Notification){focusMovedAt=ProcessInfo.processInfo.systemUptime}
    func windowDidBecomeKey(_ notification:Notification){focusMovedAt=ProcessInfo.processInfo.systemUptime}
    /// The system asks the app to reopen (the Dock icon, or the system on its own): the window comes
    /// forward, unless a click on the flower is behind the request, which wants the panel. The request
    /// can reach the app before that click does, so a request with no click behind it yet waits a moment
    /// for one (bloomReopenSettleGap). The window is the app's to show, never the system's default.
    func reopenRequested(hasVisibleWindows flag:Bool)->Bool {
        let asked=ProcessInfo.processInfo.systemUptime
        let since=asked-flowerSeenAt
        if bloomReopenFollowsFlower(sinceFlower:since) {
            BloomPanelTrace.note("reopen asked: visibleWindows=\(flag) \(BloomPanelTrace.seconds(since))s after the flower -> left alone")
            return false
        }
        BloomPanelTrace.note("reopen asked: visibleWindows=\(flag) \(BloomPanelTrace.seconds(since))s after the flower -> window forward unless a click on the flower follows")
        DispatchQueue.main.asyncAfter(deadline:.now()+bloomReopenSettleGap){[weak self] in
            guard let self=self,!self.quitting else{return}
            if self.flowerSeenAt >= asked {BloomPanelTrace.note("reopen: a click on the flower followed, window left alone");return}
            self.showDashboard()
        }
        return false
    }
    func makePanel()->BloomMenuBarPanel {
        let made=BloomMenuBarPanel(dataStore:webView.configuration.websiteDataStore,
                                   address:{[weak self] in self?.localURL},
                                   openDashboard:{[weak self] in self?.showDashboard()},
                                   openMenu:{[weak self] in self?.showStatusMenu()})
        made.didClose={[weak self] in self?.endFlowerSession()}
        panel=made
        return made
    }
    /// The status menu under the flower, from the next turn of the run loop. A run-loop timer, never
    /// a DispatchQueue.main block (see relaunchBloomGauge): the menu runs its own loop, and a chosen
    /// "Quit BloomGauge" waits in a nested one for a reply that comes back through the main queue,
    /// which a block still running keeps busy.
    func showStatusMenu(){
        _=Timer.scheduledTimer(withTimeInterval:0,repeats:false){[weak self] _ in self?.popStatusMenu()}
    }
    func popStatusMenu(){
        guard let button=statusItem?.button,button.window != nil,let menu=statusMenu else{return}
        // Just under the button, whichever way its coordinates run.
        _=menu.popUp(positioning:nil,at:NSPoint(x:0,y:button.isFlipped ? button.bounds.maxY+4 : -4),in:button)
    }
    /// Brings the dashboard forward at an allow-listed screen (from a clicked notification).
    func openScreen(_ screen:String,section:String?=nil){
        guard !quitting,let screen=bloomNotificationScreen(screen) else{return}
        showDashboard()
        guard let base=localURL,let url=bloomScreenURL(base,screen,section:section) else{pendingScreen=screen;return}
        webView.load(URLRequest(url:url))
    }
    // ---- Test my Mac (status menu and View → Test my Mac ⌘T) ----------------------------------
    /// Opening the status menu asks the collector where Test my Mac stands (one GET, no timer).
    func menuWillOpen(_ menu:NSMenu){
        if menu === statusMenu {refreshTestMyMac()}
    }
    func validateMenuItem(_ item:NSMenuItem)->Bool{
        // Only once the collector has said where Test my Mac stands; never while one is on its way.
        if item.action == #selector(testMyMac) {return !setupPreview && (nudgeMenu == .ready || nudgeMenu == .setup)}
        return true
    }
    /// One GET for the item's state; `then` runs with the state shown (nil: no usable reply).
    func refreshTestMyMac(then:((BloomNudgeMenu?)->Void)?=nil){
        guard !setupPreview,!quitting,collector?.isRunning==true else{then?(nil);return}
        nativeRequest("/api/nudge-key",action:"nudge-key",body:[:],limit:4096,method:"GET"){[weak self] status,reply in
            guard let self=self else{return}
            let state=status==200 ? bloomNudgeMenuState(reply) : nil
            if state != nil {self.showTestMyMac(reply)}
            then?(state==nil ? nil : self.nudgeMenu)
        }
    }
    /// The item's words from one reply; our own test stays "Testing…" until its result is in.
    func showTestMyMac(_ reply:[String:Any]?){
        guard let state=bloomNudgeMenuState(reply) else{return}
        nudgeMenu = nudgeRequestId != nil && state == .ready ? .testing : state
        testMyMacItem?.title=bloomNudgeMenuTitle(nudgeMenu)
        let note=bloomNudgeResultLine(reply,clock:bloomClockTime)
        testMyMacNoteItem?.title=note ?? ""
        testMyMacNoteItem?.isHidden = note==nil || nudgeMenu == .hidden
        for item in [testMyMacItem,testMyMacSeparator] {item?.isHidden = nudgeMenu == .hidden}
    }
    /// The same one request as the dashboard's Test my Mac (POST /api/nudge-key, action test,
    /// nudge_key.py): the collector keeps its own 2-minute gap and refuses in words. Without a
    /// key the dashboard opens at Control → Now → Nudge key instead.
    @objc func testMyMac(){
        guard !setupPreview,!quitting else{return}
        switch nudgeMenu {
        case .testing: return
        case .hidden:
            // Not asked yet (or the last ask failed): ask now and act on the answer. Hidden for
            // real (setup preview, a test build): nothing.
            refreshTestMyMac{[weak self] state in
                guard let self=self,let state=state,state != .hidden else{return}
                self.testMyMac()
            }
            return
        case .setup: openScreen("now",section:"nudge-key");return
        case .ready: break
        }
        let id=UUID().uuidString.lowercased()
        nudgeRequestId=id;nudgeMenu = .testing
        testMyMacItem?.title=bloomTestMyMacTestingTitle
        testMyMacNoteItem?.title=bloomNudgeSendingLine;testMyMacNoteItem?.isHidden=false
        nativeRequest("/api/nudge-key",action:"nudge-key",body:["action":"test","requestId":id,"confirmed":true],limit:4096){[weak self] status,reply in
            guard let self=self,self.nudgeRequestId==id else{return}
            if status==200 {self.watchTestMyMac(reply,id:id,since:Date());return}
            // Refused in words (400: no key, Darkbloom not running, too soon…) or no answer.
            let text=(reply?["error"] as? String).flatMap{$0.count<=400 ? $0 : nil} ?? bloomNudgeUnconfirmedLine
            self.nudgeRequestId=nil;self.nudgeMenu = .ready
            self.testMyMacItem?.title=bloomTestMyMacTitle
            self.testMyMacNoteItem?.title=text;self.testMyMacNoteItem?.isHidden=false
            self.notifyTestMyMac(title:bloomTestMyMacTitle,text:text)
            if status==0 {self.refreshTestMyMac()}
        }
    }
    /// Every 3 s until the result is in (or the collector's own wait runs out): the result
    /// line under the item, and one notification with the same words.
    func watchTestMyMac(_ reply:[String:Any]?,id:String,since:Date){
        guard nudgeRequestId==id,!quitting else{return}
        if let done=bloomNudgeDone(reply) {
            nudgePollTimer?.invalidate();nudgePollTimer=nil;nudgeRequestId=nil
            showTestMyMac(reply)
            notifyTestMyMac(title:done.label,text:done.text)
            return
        }
        if Date().timeIntervalSince(since)>bloomNudgeWaitSeconds {
            nudgePollTimer=nil;nudgeRequestId=nil
            showTestMyMac(reply);refreshTestMyMac()
            return
        }
        if let line=bloomNudgeResultLine(reply,clock:bloomClockTime) {testMyMacNoteItem?.title=line}
        nudgePollTimer=Timer.scheduledTimer(withTimeInterval:3,repeats:false){[weak self] _ in
            self?.nativeRequest("/api/nudge-key",action:"nudge-key",body:[:],limit:4096,method:"GET"){[weak self] status,reply in
                self?.watchTestMyMac(status==200 ? reply : nil,id:id,since:since)
            }
        }
    }
    /// The result as a Mac notification too (only when notifications are allowed; a click
    /// opens Control → Now, where the nudge key section keeps the same line).
    func notifyTestMyMac(title:String,text:String){
        UNUserNotificationCenter.current().getNotificationSettings{settings in
            guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else{return}
            let content=UNMutableNotificationContent()
            content.title=title;content.body=text;content.userInfo=["screen":"now"]
            UNUserNotificationCenter.current().add(UNNotificationRequest(identifier:"bloom-test-my-mac",content:content,trigger:nil))
        }
    }
    func bloomClockTime(_ at:Double)->String{
        let formatter=DateFormatter();formatter.dateStyle = .none;formatter.timeStyle = .short
        return formatter.string(from:Date(timeIntervalSince1970:at))
    }
    @objc func openSupport(){NSWorkspace.shared.open(URL(string:"https://bloomgauge.io/support")!)}
    @objc func toggleLogin(_ sender:NSMenuItem){
        guard !setupPreview else{return}
        do{if SMAppService.mainApp.status == .enabled{try SMAppService.mainApp.unregister();sender.state = .off}else{try SMAppService.mainApp.register();sender.state = .on}}
        catch{let alert=NSAlert();alert.messageText="Could not change Open at Login";alert.informativeText="Move BloomGauge into Applications first. You can also manage login items in System Settings.";alert.runModal()}
    }
    /// BloomGauge's own Quit items (⌘Q and the menu bar menu) ask first. A quit stops recording
    /// earnings and the Manager's watch (never Darkbloom), and JMe did it without noticing (Oct 26:
    /// $6 of a $8.07 day was never recorded). A sheet on the dashboard window, as the location
    /// notice does, so no timer stops while it waits. Quit goes through a run-loop timer, never a
    /// DispatchQueue.main block (see relaunchBloomGauge). A quit that arrives as an Apple event
    /// (an update, a restart or logout, the Dock, a script) never comes here.
    @objc func confirmQuit(_ sender:Any?){
        guard bloomQuitAsks(preview:setupPreview,collectorRunning:collector?.isRunning == true,
                            quitUnderway:quitting || pendingTermination,sheetOpen:window.attachedSheet != nil) else{NSApp.terminate(sender);return}
        showDashboard()
        let alert=NSAlert();alert.messageText=bloomQuitAskTitle;alert.informativeText=bloomQuitAskText
        alert.addButton(withTitle:bloomQuitAskKeep);alert.addButton(withTitle:bloomQuitAskQuit)
        alert.beginSheetModal(for:window){response in
            guard response == .alertSecondButtonReturn else{return}
            _ = Timer.scheduledTimer(withTimeInterval:0.5,repeats:false){_ in NSApp.terminate(nil)}
        }
    }
    /// Open at Login as the setup screen shows it.
    func loginItemState()->String{
        let status=SMAppService.mainApp.status
        return bloomLoginItemState(enabled:status == .enabled,requiresApproval:status == .requiresApproval,preview:setupPreview)
    }
    /// Turns Open at Login on (setup never turns it off; that stays in the app menu). Nothing in the setup preview.
    func enableOpenAtLogin(){
        guard !setupPreview,SMAppService.mainApp.status != .enabled else{return}
        do{try SMAppService.mainApp.register()}
        catch{NSLog("BloomGauge: Open at Login failed: %@",error.localizedDescription)}
        NSApp.mainMenu?.items.first?.submenu?.item(withTitle:"Open at Login")?.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }
    /// Asks macOS once for notifications, at setup's main button instead of at the first notice.
    func askNotificationPermission(){
        guard !setupPreview else{return}
        UNUserNotificationCenter.current().getNotificationSettings{settings in
            guard settings.authorizationStatus == .notDetermined else{return}
            DispatchQueue.main.async{
                guard !BloomNotificationRelay.askedPermission else{return}
                BloomNotificationRelay.askedPermission=true
                UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound]){_,error in
                    if let error=error {NSLog("BloomGauge: notification permission failed: %@",error.localizedDescription)}
                }
            }
        }
    }
    /// Setup screen commands: the login item's state; Software Update (Open at Login first, so
    /// BloomGauge opens again after the restart); and the main button's settings. Answers with
    /// a `bloom-setup-result` event.
    func handleSetup(_ command:BloomSetupCommand){
        var opened=false
        if command.action=="software-update" {
            enableOpenAtLogin()
            if !setupPreview {opened=NSWorkspace.shared.open(bloomSoftwareUpdateURL)}
        }
        if command.action=="finish" {
            if command.openAtLogin {enableOpenAtLogin()}
            if command.notifications {askNotificationPermission()}
        }
        var moved=false
        if command.action=="move-to-applications" {moved=moveToApplications()}
        var watching=false
        if command.action=="watch",let url=command.watchURL,let name=command.watchName {watching=startWatching(url:url,name:name,remember:true)}
        if command.action=="stop-watching" {stopWatching()}
        let reply:[String:Any]=["requestId":command.requestId,"openAtLogin":loginItemState(),"opened":opened,"moved":moved,"watching":watching]
        guard let data=try? JSONSerialization.data(withJSONObject:reply),let json=String(data:data,encoding:.utf8) else{return}
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('bloom-setup-result',{detail:\(json)}))",completionHandler:nil)
    }
    /// Setup's step 0, "Move and reopen" (lib/setup-flow.ts locationStep): copies this app into
    /// Applications (or ~/Applications when that isn't writable), replies, then quits; a helper
    /// waits for this process to end, opens the copy and ejects the disk image it ran from. The
    /// running copy is never deleted; a copy already in the way goes to the Trash, never rm.
    /// Nothing in the setup preview or from Applications. False: nothing moved, and the
    /// screen says to drag it in Finder (today's notice).
    func moveToApplications()->Bool{
        guard !setupPreview,appLocation != .applications,!quitting,!pendingTermination else{return false}
        let files=FileManager.default
        let source=Bundle.main.bundleURL.path
        // A non-admin account has no writable /Applications: make ~/Applications (that exact
        // path, nothing above it) so it isn't always told to drag.
        let userApplications=NSHomeDirectory()+"/Applications"
        if !files.fileExists(atPath:userApplications) {try? files.createDirectory(atPath:userApplications,withIntermediateDirectories:false)}
        guard let plan=bloomMovePlan(source:source,home:NSHomeDirectory(),canWrite:{files.isWritableFile(atPath:$0)}) else{return false}
        let destination=URL(fileURLWithPath:plan.destination)
        if files.fileExists(atPath:plan.destination) {
            // macOS runs a quarantined Downloads copy from a temporary place even when a copy is
            // in Applications already: moving again would loop. The Finder steps say what to do.
            if appLocation == .temporary {showLocationNotice();return false}
            // Only the planned destination, which bloomMovePlan checked is inside Applications.
            guard (try? files.trashItem(at:destination,resultingItemURL:nil)) != nil else{return false}
        }
        do{try files.copyItem(at:URL(fileURLWithPath:source),to:destination)}
        catch{
            NSLog("BloomGauge: move to Applications failed: %@",error.localizedDescription)
            if files.fileExists(atPath:plan.destination) {try? files.trashItem(at:destination,resultingItemURL:nil)}
            return false
        }
        // The copy keeps the download's quarantine flag, and macOS would translocate it again
        // (step 0 forever): clear it from the bundle path only. The person already chose to
        // open this app; Gatekeeper checked it then.
        removexattr(plan.destination,"com.apple.quarantine",0)
        let volume=appLocation == .diskImage ? bloomEjectableVolume((try? Bundle.main.bundleURL.resourceValues(forKeys:[.volumeURLKey]))?.volume?.path) : nil
        let helper=Process();helper.executableURL=URL(fileURLWithPath:"/bin/sh")
        helper.arguments=bloomReopenArguments(pid:ProcessInfo.processInfo.processIdentifier,destination:plan.destination,volume:volume)
        do{try helper.run()}
        catch{NSLog("BloomGauge: reopen helper failed: %@",error.localizedDescription);return false}
        // A run-loop timer, never a DispatchQueue.main block: see relaunchBloomGauge for why.
        _ = Timer.scheduledTimer(withTimeInterval:0.5,repeats:false){_ in NSApp.terminate(nil)}
        return true
    }
    /// Setup's flow C, Connect: the other Mac's own dashboard (its Phone access page over
    /// Tailscale, read-only there) fills this window under a "Watching {name} · Change" bar, and
    /// is remembered as home (`remember`). Only an exact private dashboard address
    /// (isBloomPeerDashboard). Nothing in the setup preview. False: nothing changed.
    @discardableResult func startWatching(url:String,name:String,remember:Bool)->Bool{
        guard !setupPreview,let home=bloomWatchHome(url:url,name:name),let content=window.contentView else{return false}
        stopWatching(forget:false)
        let bar=NSView(frame:NSRect(x:0,y:content.bounds.height-bloomWatchBarHeight,width:content.bounds.width,height:bloomWatchBarHeight))
        bar.autoresizingMask=[.width,.minYMargin]
        let label=NSTextField(labelWithString:bloomWatchHeader(home.name))
        label.font=NSFont.systemFont(ofSize:12,weight:.medium);label.textColor = .secondaryLabelColor
        label.frame=NSRect(x:16,y:(bloomWatchBarHeight-17)/2,width:content.bounds.width-140,height:17);label.autoresizingMask=[.width]
        label.lineBreakMode = .byTruncatingTail
        let change=NSButton(title:bloomWatchChangeTitle,target:self,action:#selector(stopWatchingPressed))
        change.bezelStyle = .inline;change.font=NSFont.systemFont(ofSize:11,weight:.medium)
        change.sizeToFit();change.frame.origin=NSPoint(x:content.bounds.width-change.frame.width-14,y:(bloomWatchBarHeight-change.frame.height)/2)
        change.autoresizingMask=[.minXMargin]
        bar.addSubview(label);bar.addSubview(change)
        let configuration=WKWebViewConfiguration()  // the default store: that Mac's own page and session
        let view=WKWebView(frame:NSRect(x:0,y:0,width:content.bounds.width,height:content.bounds.height-bloomWatchBarHeight),configuration:configuration)
        view.autoresizingMask=[.width,.height]
        let unreachable=NSTextField(wrappingLabelWithString:bloomWatchUnreachable(home.name))
        unreachable.textColor = .secondaryLabelColor;unreachable.alignment = .center;unreachable.isHidden=true
        unreachable.frame=NSRect(x:40,y:(content.bounds.height-bloomWatchBarHeight)/2-20,width:content.bounds.width-80,height:40)
        unreachable.autoresizingMask=[.width,.minYMargin,.maxYMargin]
        let navigation=BloomPeerNavigation(host:home.url.host ?? "",port:bloomPeerPort(home.url),unreachable:unreachable)
        view.navigationDelegate=navigation
        content.addSubview(bar);content.addSubview(unreachable);content.addSubview(view)
        peerView=view;peerNavigation=navigation;watchBar=bar
        webView.isHidden=true;message.isHidden=true
        view.load(URLRequest(url:home.url))
        if remember {UserDefaults.standard.set(["url":url,"name":home.name],forKey:watchHomeDefaultsKey)}
        return true
    }
    /// Change: back to this Mac's own dashboard; home is forgotten (`forget`).
    func stopWatching(forget:Bool=true){
        peerView?.stopLoading();peerView?.removeFromSuperview();watchBar?.removeFromSuperview();peerNavigation?.unreachable.removeFromSuperview()
        peerView=nil;peerNavigation=nil;watchBar=nil
        webView.isHidden=false
        if forget {UserDefaults.standard.removeObject(forKey:watchHomeDefaultsKey)}
    }
    @objc func stopWatchingPressed(){stopWatching()}
    /// At launch: the remembered home, if any (checked again, never trusted as saved).
    func restoreWatchHome(){
        guard !setupPreview,let saved=UserDefaults.standard.dictionary(forKey:watchHomeDefaultsKey),
              let url=saved["url"] as? String,let name=saved["name"] as? String else{return}
        if !startWatching(url:url,name:name,remember:false) {UserDefaults.standard.removeObject(forKey:watchHomeDefaultsKey)}
    }
    /// Add another Mac's Share… button: the macOS share sheet (AirDrop, Messages, Mail…) for the
    /// one static download link, beside the button. The page only says where the button is.
    func shareAddAnotherMacLink(_ command:BloomShareCommand){
        guard let link=URL(string:bloomAddAnotherMacLink) else{return}
        let picker=NSSharingServicePicker(items:[link])
        sharePicker=picker
        let anchor=bloomShareAnchor(command,zoom:Double(webView.pageZoom),bounds:webView.bounds,flipped:webView.isFlipped)
        picker.show(relativeTo:anchor,of:webView,preferredEdge:webView.isFlipped ? .maxY : .minY)
    }
    @objc func reload(){ if let url=localURL {message.stringValue="Reconnecting…";message.isHidden=false;webView.load(URLRequest(url:url))} }
    @objc func zoomIn(){webView.pageZoom=min(2.5,webView.pageZoom+0.1)}
    @objc func zoomOut(){webView.pageZoom=max(0.75,webView.pageZoom-0.1)}
    @objc func zoomReset(){webView.pageZoom=1}
    @objc func about(){
        let shown=bloomAboutVersion(version:Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? "",beta:betaNumber)
        var options:[NSApplication.AboutPanelOptionKey:Any]=[.applicationName:"BloomGauge",.applicationVersion:shown.application,.credits:NSAttributedString(string:"An independent companion for Darkbloom, formerly Bloomkeeper. Not affiliated with Darkbloom or Eigen Labs.\nA local dashboard for Darkbloom earnings and your Mac’s hardware.\nIncludes opt-in model experiments. Sensor mappings adapted from Stats (MIT).")]
        if let build=shown.build{options[.version]=build}
        NSApp.orderFrontStandardAboutPanel(options:options)
    }
    /// The collector's copy of the update's state, for problem reports (update_guard.py
    /// NativeUpdateState). Only to the local collector; nothing when it isn't running.
    func sendUpdateState(){
        guard let updates=updates,!setupPreview,collector?.isRunning==true else{return}
        updateAdmissionRequest(updates.stateBody(location:appLocation)){[weak self] status,reply in
            // The phone's Install now: the collector hands it over once, in this reply.
            if status==200,reply?["installNow"] as? Bool==true {self?.phoneInstallNow()}
        }
    }
    /// Install now from the phone: Install Update Now, the same path as the Mac's (its safety
    /// check refuses during a model switch, warm-up, queued switch or provider command, with
    /// "Update postponed" on the Mac and "blocked" for the phone to read). Nothing if no update
    /// waits, an install, quit or quiet probe is already under way, or the cache permission's
    /// sheet is open (a quit is refused while it is).
    func phoneInstallNow(){
        // A quiet probe is asking the collector right now: run this when it gives up.
        if quietProbeInFlight,updates?.quietInstallWaiting==true {phoneInstallWanted=true;return}
        guard let updates=updates,BloomQuietInstallPolicy.phoneInstall(
            updateWaiting:updates.quietInstallWaiting,
            busy:quietPending != nil || pendingTermination || quitting || quietProbeInFlight || updates.installing || cachePermissionOpen) else{return}
        updates.installNow(nil)
    }
    func phoneInstallAfterProbe(){
        guard phoneInstallWanted else{return}
        phoneInstallWanted=false;phoneInstallNow()
    }
    func publishUpdateStatus(_ requestId:String? = nil){
        guard webView != nil else{return}
        let snapshot=updates.map{$0.snapshot(requestId:requestId).merging(["restartSuggested":restartOffer(),"location":appLocation.rawValue]){_,new in new}} ?? ["requestId":requestId as Any? ?? NSNull(),"available":false,
            "installedVersion":Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? "Unknown",
            "automaticChecks":false,"automaticUpdates":false,"canCheck":false,"checking":false,"lastCheck":NSNull(),"status":"idle","error":NSNull()]
        guard let data=try? JSONSerialization.data(withJSONObject:snapshot),let json=String(data:data,encoding:.utf8) else{return}
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('bloom-updates-status',{detail:\(json)}))",completionHandler:nil)
    }
    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage){
        if message.name=="bloomUpdates" {
            guard isBloomUpdateFrame(message.frameInfo.request.url,localURL:localURL,
                                     isMainFrame:message.frameInfo.isMainFrame,belongsToDashboard:message.webView === webView),
                  let command=BloomUpdateBridgeCommand(message.body) else{return}
            if let updates=updates {
                if command.action=="check"{updates.checkNow(nil)}
                if command.action=="set-automatic",let enabled=command.enabled{updates.setAutomaticChecks(enabled)}
                // Restart to update in the App updates panel: Install Update Now, safety check and all.
                if command.action=="install-now",updates.quietInstallWaiting{updates.installNow(nil)}
            }
            publishUpdateStatus(command.requestId);return
        }
        if message.name=="bloomAppearance" {
            guard message.webView === webView,message.frameInfo.isMainFrame,
                  let url=message.frameInfo.request.url,url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port,
                  let choice=message.body as? String,["system","light","dark"].contains(choice) else{return}
            NSApp.appearance = bloomAppearanceName(choice).flatMap{NSAppearance(named:$0)}
            if !setupPreview {UserDefaults.standard.set(choice,forKey:appearanceDefaultsKey)}
            return
        }
        if message.name=="bloomSetup" {
            guard message.webView === webView,message.frameInfo.isMainFrame,
                  let url=message.frameInfo.request.url,url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port,
                  let command=BloomSetupCommand(message.body) else{return}
            handleSetup(command);return
        }
        if message.name=="bloomShare" {
            guard message.webView === webView,message.frameInfo.isMainFrame,
                  let url=message.frameInfo.request.url,url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port,
                  let command=BloomShareCommand(message.body) else{return}
            shareAddAnotherMacLink(command);return
        }
        if message.name=="bloomDiagnostics" {
            guard message.webView === webView,message.frameInfo.isMainFrame,
                  let url=message.frameInfo.request.url,url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port else{return}
            saveDiagnostics(message.body);return
        }
        guard message.name=="bloomAccount",message.webView === webView,message.frameInfo.isMainFrame,
              let url=message.frameInfo.request.url,url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port,
              let body=message.body as? [String:String] else{return}
        if body["action"]=="connect"{reputationConnection?.connect()}
        if body["action"]=="disconnect"{reputationConnection?.disconnect()}
        if let command=BloomCachePermissionCommand(body){changeCachePermission(command)}
    }
    func cachePermissionResult(_ requestId:String,_ status:String){
        guard let data=try? JSONSerialization.data(withJSONObject:["requestId":requestId,"status":status]),
              let json=String(data:data,encoding:.utf8) else{return}
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('bloom-cache-permission-result',{detail:\(json)}))",completionHandler:nil)
    }
    func finishCachePermission(_ command:BloomCachePermissionCommand,_ status:String){
        cachePermissionOpen=false
        cachePermissionReceipts[command.requestId]=status
        cachePermissionResult(command.requestId,status)
    }
    func changeCachePermission(_ command:BloomCachePermissionCommand){
        guard !setupPreview else{cachePermissionResult(command.requestId,"unavailable");return}
        guard !quitting,!pendingTermination,!updateTermination else{cachePermissionResult(command.requestId,"busy");return}
        if let prior=cachePermissionReceipts[command.requestId]{cachePermissionResult(command.requestId,prior);return}
        guard !cachePermissionOpen else{cachePermissionResult(command.requestId,"busy");return}
        // Bound receipts without forgetting an old request and repeating it.
        guard cachePermissionReceipts.count<256 else{cachePermissionResult(command.requestId,"unavailable");return}
        guard let script=bloomCachePermissionScript(action:command.action,user:NSUserName(),uid:getuid()) else{
            cachePermissionResult(command.requestId,"unavailable");return
        }
        cachePermissionOpen=true
        let enabling=command.action=="cache-setup",alert=NSAlert()
        alert.messageText=enabling ? "Enable optional cache recovery?" : "Remove BloomGauge’s cache permission?"
        alert.informativeText=enabling
            ? "macOS will ask for administrator approval once. This allows your Mac account to run only /usr/sbin/purge with no arguments without another password prompt. BloomGauge never receives your password. Setup does not clear cache or start a model. You can remove BloomGauge’s permission here later."
            : "macOS will ask for administrator approval to remove only BloomGauge’s exact cache-cleanup permission. Other administrator rules are left alone. This does not stop a model or clear cache."
        alert.addButton(withTitle:enabling ? "Continue" : "Remove permission");alert.addButton(withTitle:"Cancel")
        alert.beginSheetModal(for:window){[weak self] response in
            guard let self=self else{return}
            guard response == .alertFirstButtonReturn else{self.finishCachePermission(command,"cancelled");return}
            // NSAppleScript executes on the main thread and lets macOS own the
            // authentication UI. Raw authorization errors are never sent to JS.
            DispatchQueue.main.async {
                var error:NSDictionary?
                guard let appleScript=NSAppleScript(source:script) else{self.finishCachePermission(command,"failed");return}
                appleScript.executeAndReturnError(&error)
                let status=error == nil ? "completed" : (error?[NSAppleScript.errorNumber] as? Int == -128 ? "cancelled" : "failed")
                self.finishCachePermission(command,status)
            }
        }
    }

    func diagnosticsResult(_ requestId:String,_ status:String){
        guard let data=try? JSONSerialization.data(withJSONObject:["requestId":requestId,"status":status]),
              let json=String(data:data,encoding:.utf8) else{return}
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('bloom-diagnostics-saved',{detail:\(json)}))",completionHandler:nil)
    }
    func saveDiagnostics(_ value:Any){
        guard let body=value as? [String:String],body["action"]=="save",let requestId=body["requestId"],
              UUID(uuidString:requestId) != nil else{return}
        let csv=body["format"]=="csv"
        guard !diagnosticsSaveOpen,let text=body["content"],let data=text.data(using:.utf8),data.count<=(csv ? 5_000_000 : 262144) else{diagnosticsResult(requestId,"failed");return}
        if csv{
            // The earnings export: plain CSV text with the known header, never a path from the page.
            guard text.hasPrefix("date,model,earnings_usd,tokens,jobs,tiny_jobs\n") else{diagnosticsResult(requestId,"failed");return}
        }else{
            guard let report=(try? JSONSerialization.jsonObject(with:data)) as? [String:Any],
                  report["schema"] as? String == "bloom-diagnostics-v1" else{diagnosticsResult(requestId,"failed");return}
        }
        diagnosticsSaveOpen=true
        let panel=NSSavePanel()
        if csv{panel.title="Save earnings export";panel.nameFieldStringValue="BloomGauge earnings.csv";panel.allowedContentTypes=[.commaSeparatedText]}
        else{panel.title="Save reviewed diagnostics";panel.nameFieldStringValue="BloomGauge diagnostics.json";panel.allowedContentTypes=[.json]}
        panel.canCreateDirectories=true
        panel.beginSheetModal(for:window){[weak self] response in
            guard let self=self else{return};self.diagnosticsSaveOpen=false
            guard response == .OK,let url=panel.url else{self.diagnosticsResult(requestId,"cancelled");return}
            do{try data.write(to:url,options:.atomic);try FileManager.default.setAttributes([.posixPermissions:0o600],ofItemAtPath:url.path);self.diagnosticsResult(requestId,"saved")}
            catch{self.diagnosticsResult(requestId,"failed")}
        }
    }
    func windowShouldClose(_ sender:NSWindow)->Bool{if sender === window{sender.orderOut(nil);syncDockIcon();noticeFirstClose();return false};return true}
    /// Closing the window only hides it. The first close says so once (Slack, Oct 1: does the app
    /// have to stay open to keep updating?): a Mac notification when banners are allowed, else
    /// a short note under the menu bar icon.
    func noticeFirstClose(){
        guard !setupPreview,!UserDefaults.standard.bool(forKey:closeNoticeDefaultsKey) else{return}
        UNUserNotificationCenter.current().getNotificationSettings{settings in
            let banners=settings.authorizationStatus == .authorized && settings.alertStyle != .none
            DispatchQueue.main.async{
                switch bloomCloseNotice(shown:UserDefaults.standard.bool(forKey:closeNoticeDefaultsKey),
                                        preview:self.setupPreview,banners:banners){
                case .notification?:
                    let content=UNMutableNotificationContent();content.title=bloomCloseNoticeTitle;content.body=bloomCloseNoticeText
                    UNUserNotificationCenter.current().add(UNNotificationRequest(identifier:"bloom-close-notice",content:content,trigger:nil))
                case .menuBar?:
                    guard self.showCloseNoticeAtLeaf() else{return}
                case nil:
                    return
                }
                UserDefaults.standard.set(true,forKey:closeNoticeDefaultsKey)
            }
        }
    }
    /// The close notice without notifications: a popover under the menu bar icon for 8 seconds
    /// (a click anywhere closes it sooner). False when the menu bar icon isn't there to point at.
    func showCloseNoticeAtLeaf()->Bool{
        guard let button=statusItem?.button,button.window != nil else{return false}
        let title=NSTextField(labelWithString:bloomCloseNoticeTitle);title.font = .boldSystemFont(ofSize:NSFont.systemFontSize)
        let body=NSTextField(wrappingLabelWithString:bloomCloseNoticeText);body.preferredMaxLayoutWidth=260
        body.widthAnchor.constraint(equalToConstant:260).isActive=true
        let stack=NSStackView(views:[title,body]);stack.orientation = .vertical;stack.alignment = .leading;stack.spacing=4
        stack.edgeInsets=NSEdgeInsets(top:12,left:14,bottom:12,right:14)
        stack.setFrameSize(stack.fittingSize)
        let controller=NSViewController();controller.view=stack
        let popover=NSPopover();popover.behavior = .transient;popover.contentViewController=controller;popover.contentSize=stack.fittingSize
        closeNotice=popover
        popover.show(relativeTo:button.bounds,of:button,preferredEdge:.minY)
        DispatchQueue.main.asyncAfter(deadline:.now()+8){[weak self] in self?.closeNotice?.performClose(nil);self?.closeNotice=nil}
        return true
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool{reopenRequested(hasVisibleWindows:flag)}
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!){message.isHidden=true;starting=false}
    func webView(_ webView:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){fail("Could not load the dashboard. Choose View → Reload Dashboard.")}
    func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void){
        guard let url=navigationAction.request.url else{decisionHandler(.cancel);return}
        if url.scheme=="http",url.host=="127.0.0.1",url.port==localURL?.port{decisionHandler(.allow);return}
        let slackSource = url.scheme == "https" && url.user == nil && url.password == nil && url.port == nil && url.query == nil && url.fragment == nil &&
            url.host?.range(of: "^[a-z0-9][a-z0-9-]*\\.slack\\.com$", options: .regularExpression) != nil &&
            url.path.range(of: "^/archives/[CG][A-Z0-9]+/p[0-9]{15,20}$", options: .regularExpression) != nil
        let peerDashboard = navigationAction.navigationType == .linkActivated && navigationAction.sourceFrame.isMainFrame && isBloomPeerDashboard(url)
        let helpLink = navigationAction.navigationType == .linkActivated && navigationAction.sourceFrame.isMainFrame && isBloomHelpLink(url)
        if helpLink || peerDashboard || slackSource || (url.scheme=="https" && ["console.darkbloom.dev","tailscale.com","login.tailscale.com"].contains(url.host ?? "")){NSWorkspace.shared.open(url)}
        decisionHandler(.cancel)
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool{false}
    /// Restart BloomGauge (1.60, native/app_restart.py): every 5 s the collector is asked
    /// whether a person asked for a restart (the Mac's page or the owner's phone) and nothing
    /// holds it. The collector says yes once; a waiting update goes through Install Now instead.
    func restartPoll(){
        // Not while a quit couldn't happen (an open sheet, an install under way): the ask stays
        // waiting in the collector instead of being taken and dropped.
        guard !setupPreview,!quitting,!pendingTermination,!cachePermissionOpen,updates?.installing != true,
              collector?.isRunning==true else{return}
        nativeRequest("/api/app/restart/native",action:"app-restart",body:[:],limit:256){[weak self] status,reply in
            if status==200,reply?["relaunch"] as? Bool==true {self?.relaunchBloomGauge()}
        }
    }
    /// Quits the person's way (applicationShouldTerminate: the collector stops gracefully;
    /// Darkbloom keeps running), and a helper opens this same app again once this process has
    /// ended. If the quit is refused (a sheet is open) the helper gives up and nothing opens twice.
    func relaunchBloomGauge(){
        guard !setupPreview,!quitting,!pendingTermination,!cachePermissionOpen else{return}
        let helper=Process();helper.executableURL=URL(fileURLWithPath:"/bin/sh")
        helper.arguments=bloomRelaunchArguments(pid:ProcessInfo.processInfo.processIdentifier,bundle:Bundle.main.bundleURL.path)
        do{try helper.run()}
        catch{NSLog("BloomGauge: relaunch helper failed: %@",error.localizedDescription);return}
        NSLog("BloomGauge: restarting (asked from its page or the phone)")
        // A run-loop timer, never a DispatchQueue.main block: terminate answers .terminateLater and
        // waits in a nested run loop for the collector's stop, which comes back through the main
        // queue. Called from inside a main-queue block that queue is busy, so the reply never ran
        // and the app sat in its own quit with the collector already down (Oct 15, 9:33 PM CT).
        _ = Timer.scheduledTimer(withTimeInterval:0.5,repeats:false){_ in NSApp.terminate(nil)}
        // Still here after 45 s: the quit was refused. The helper goes, so a later Quit of the
        // person's own never reopens BloomGauge.
        DispatchQueue.main.asyncAfter(deadline:.now()+45){if helper.isRunning {helper.terminate()}}
    }
    func updateAdmissionRequest(_ body:[String:Any],completion:@escaping (Int,[String:Any]?)->Void){
        nativeRequest("/api/update/native",action:"update",body:body,limit:4096,completion:completion)
    }
    /// POSTs JSON to one of the collector's native routes: token header, no cookies, no redirects,
    /// 5 s, and a reply of at most `limit` bytes. Completes on the main thread (status 0 on failure).
    /// `method` "GET" reads instead (no body); the token and action headers go the same way.
    func nativeRequest(_ path:String,action:String,body:[String:Any],limit:Int,method:String="POST",completion:@escaping (Int,[String:Any]?)->Void){
        guard let localURL=localURL,localURL.scheme=="http",localURL.host=="127.0.0.1",
              let url=URL(string:path,relativeTo:localURL)?.absoluteURL,
              let data=try? JSONSerialization.data(withJSONObject:body) else{completion(0,nil);return}
        var request=URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:5)
        request.httpMethod=method;if method != "GET" {request.httpBody=data}
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.setValue(nativeToken,forHTTPHeaderField:"X-Bloom-Native")
        request.setValue(action,forHTTPHeaderField:"X-Bloom-Action")
        let configuration=URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForResource=5;configuration.httpShouldSetCookies=false
        let session=URLSession(configuration:configuration,delegate:BloomLocalUpdateSessionDelegate(),delegateQueue:nil)
        session.dataTask(with:request){data,response,error in
            let status=(response as? HTTPURLResponse)?.statusCode ?? 0
            let result=(data != nil && data!.count<=limit) ? ((try? JSONSerialization.jsonObject(with:data!)) as? [String:Any]) : nil
            session.finishTasksAndInvalidate()
            DispatchQueue.main.async{completion(error == nil ? status : 0,result)}
        }.resume()
    }
    /// Guardian outside alarm (G7): the collector checks in before macOS sleeps or powers off,
    /// and right after a wake. Harmless without the alarm (off, or no such route).
    func observeLifecycle(){
        let center=NSWorkspace.shared.notificationCenter
        for (name,event) in [(NSWorkspace.willSleepNotification,"will-sleep"),(NSWorkspace.didWakeNotification,"did-wake"),(NSWorkspace.willPowerOffNotification,"will-power-off")] {
            lifecycleObservers.append(center.addObserver(forName:name,object:nil,queue:.main){[weak self] _ in
                // Sleep and power-off go ahead once this returns: wait up to 3 s for the check-in.
                self?.lifecycleRequest(["event":event],wait:event=="did-wake" ? 0 : 3)
            })
        }
    }
    /// POSTs a lifecycle event to the collector (token route; no cookies, no redirects, 3 s).
    /// With `wait` it blocks the calling thread until the reply or the deadline. The reply is
    /// handled on the session's own queue, never the main one, so the wait can't deadlock.
    func lifecycleRequest(_ body:[String:Any],wait:TimeInterval){
        guard !setupPreview,collector?.isRunning==true,let event=body["event"] as? String,bloomLifecycleEvents.contains(event),
              let localURL=localURL,localURL.scheme=="http",localURL.host=="127.0.0.1",
              let url=URL(string:"/api/lifecycle/native",relativeTo:localURL)?.absoluteURL,
              let data=try? JSONSerialization.data(withJSONObject:body) else{return}
        var request=URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:3)
        request.httpMethod="POST";request.httpBody=data
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.setValue(nativeToken,forHTTPHeaderField:"X-Bloom-Native")
        request.setValue("lifecycle",forHTTPHeaderField:"X-Bloom-Action")
        let configuration=URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForResource=3;configuration.httpShouldSetCookies=false
        let session=URLSession(configuration:configuration,delegate:BloomLocalUpdateSessionDelegate(),delegateQueue:nil)
        let done=DispatchSemaphore(value:0)
        session.dataTask(with:request){_,_,_ in session.finishTasksAndInvalidate();done.signal()}.resume()
        if wait>0 {_=done.wait(timeout:.now()+wait)}
    }
    func cancelUpdateTermination(){
        if quietPending != nil || quietAttempt {dropQuietProbe();quietAttempt=false;UserDefaults.standard.removeObject(forKey:quietRelaunchDefaultsKey)}
        guard updateTermination,pendingTermination,!quitting else{return}
        updateAdmission?.cancel();pendingTermination=false;terminationAttempt=nil;updateTermination=false
        NSApp.reply(toApplicationShouldTerminate:false)
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        // A quit from Sparkle's installer is always an update and always gets the safety
        // check; it is quiet when the quiet path started it. Any other quit (menu, Dock,
        // logout) is a person's Quit: never refused silently, and it cancels a quiet attempt.
        let fromSparkle=sparkleQuitRequest()
        if fromSparkle {manualInstallAt=nil}  // Sparkle asked to quit: the install went ahead
        // Guardian outside alarm: Sparkle's quit is an update; macOS says restart, shut down or log out.
        quitReason=bloomQuitReason(fromSparkle:fromSparkle,appleEventReason:NSAppleEventManager.shared().currentAppleEvent?.attributeDescriptor(forKeyword:AEKeyword(kAEQuitReason))?.enumCodeValue)
        let pending=quietPending
        quietPending=nil
        let release={[weak self] in if let probe=pending?.probe,let self=self {bloomReleaseQuietProbe(probe,send:self.admissionSend)}}
        let waited=updates?.waitingSince.map{Date().timeIntervalSince1970-$0} ?? 0
        let quiet:(automatic:Bool,requestId:String?)?=fromSparkle && quietIntent
            ? (pending?.automatic ?? BloomQuietInstallPolicy.automatic(waiting:waited),pending?.probe?.requestId) : nil
        if !fromSparkle && pending != nil {release();updates?.quietInstallPostponed()}
        if cachePermissionOpen{if quiet != nil {release();postponeQuietInstall()};return .terminateCancel}
        guard let process=collector,process.isRunning else{return .terminateNow}
        if pendingTermination{if quiet != nil {release()};return .terminateLater}
        pendingTermination=true
        let attempt=UUID();terminationAttempt=attempt
        quietAttempt = quiet != nil
        if fromSparkle || updates?.requiresSafeTermination() == true {
            updateTermination=true
            let admission=BloomUpdateAdmission(send:{[weak self] body,completion in
                guard let self=self else{completion(0,nil);return}
                self.updateAdmissionRequest(body,completion:completion)
            })
            updateAdmission=admission
            // Even a local preflight failure must reply after this delegate has
            // returned terminateLater, never from inside the initial callback.
            DispatchQueue.main.async { [weak self] in
            guard let self=self,self.pendingTermination,self.terminationAttempt==attempt else{admission.cancel();return}
            admission.begin(automatic:quiet?.automatic ?? false,requestId:quiet?.requestId,ready:{[weak self] in
                guard let self=self,self.pendingTermination,self.terminationAttempt==attempt else{admission.cancel();return}
                self.beginCollectorTermination(process,attempt:attempt)
            },failed:{[weak self] message in
                guard let self=self,self.pendingTermination,self.terminationAttempt==attempt else{return}
                self.pendingTermination=false;self.terminationAttempt=nil;self.updateTermination=false
                if quiet != nil {
                    // Nobody asked for this install: wait quietly for the next good moment.
                    release();self.postponeQuietInstall();self.updates?.quietRefused("confirm-failed")
                    NSApp.reply(toApplicationShouldTerminate:false)
                    return
                }
                self.updates?.installationBlocked(message)
                NSApp.reply(toApplicationShouldTerminate:false)
                self.showDashboard()
                let alert=NSAlert();alert.messageText="Update postponed"
                alert.informativeText=message;alert.addButton(withTitle:"OK");alert.beginSheetModal(for:self.window)
            })
            }
        } else {
            updateTermination=false
            // Intentional Quit preserves its existing behavior. Update admission
            // is only required for a termination initiated by the installer. If Sparkle's
            // installer is still waiting from a postponed quiet attempt, it will install and
            // relaunch after this Quit: the relaunched app then closes again.
            quitRecordOnExit = updates?.installerArmed == true
            beginCollectorTermination(process,attempt:attempt)
        }
        return .terminateLater
    }
    func beginCollectorTermination(_ process:Process,attempt:UUID){
        guard pendingTermination,terminationAttempt==attempt else{return}
        quitting=true
        reputationConnection?.refreshTimer?.invalidate()
        reputationConnection?.accountView?.stopLoading()
        notificationRelay?.stop()
        // Stop only our collector. Never signal Darkbloom or force-kill it.
        process.terminationHandler={ [weak self] _ in DispatchQueue.main.async {
            guard let self=self,self.pendingTermination,self.terminationAttempt==attempt else{return}
            self.pendingTermination=false;self.terminationAttempt=nil;NSApp.reply(toApplicationShouldTerminate:true)
        } }
        if !process.isRunning{pendingTermination=false;terminationAttempt=nil;NSApp.reply(toApplicationShouldTerminate:true);return}
        // Guardian outside alarm: the collector's last check-in says why it goes quiet (at most 2 s).
        lifecycleRequest(["event":"will-quit","reason":quitReason],wait:2)
        process.terminate()
        DispatchQueue.main.asyncAfter(deadline:.now()+30){[weak self] in
            guard let self=self,self.pendingTermination,self.terminationAttempt==attempt else{return}
            self.pendingTermination=false;self.terminationAttempt=nil
            if !process.isRunning{NSApp.reply(toApplicationShouldTerminate:true);return}
            self.updateAdmission?.cancel()
            self.quitting=false;self.quitRecordOnExit=false
            process.terminationHandler={ [weak self] stopped in let status=bloomExitStatus(stopped);DispatchQueue.main.async {self?.collectorStopped(status)} }
            self.startNotificationRelay()
            NSApp.reply(toApplicationShouldTerminate:false)
            if self.quietAttempt {self.updateTermination=false;self.postponeQuietInstall();self.updates?.quietRefused("collector-slow");return}
            self.fail("BloomGauge is still saving local state. Please try the update or Quit again in a moment.");self.showDashboard()
        }
    }
    func applicationWillTerminate(_ notification:Notification){
        quitting=true;collector?.terminationHandler=nil;notificationRelay?.stop()
        // Timed from the actual exit, so the installer's relaunch finds it fresh.
        if quitRecordOnExit {
            UserDefaults.standard.set(bloomQuitRelaunchRecord(now:Date().timeIntervalSince1970),forKey:quietRelaunchDefaultsKey)
            CFPreferencesAppSynchronize(kCFPreferencesCurrentApplication)
        }
    }
}

/// Fixed identity of the dashboard window's persistent WebKit data store.
let dashboardStoreID=UUID(uuidString:"F90F7395-494B-4DFE-87C0-2C98B71DEB3F")!

// BEGIN session cookie policy (compiled directly by its regression test).
func bloomSessionCookie(url:URL, token:String) -> HTTPCookie? {
    guard url.scheme == "http", url.host == "127.0.0.1", let port = url.port, port > 0,
          token.count >= 32, token.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "-" }) else { return nil }
    return HTTPCookie(properties:[.name:"bloom_session", .value:token, .domain:"127.0.0.1", .path:"/",
                                  HTTPCookiePropertyKey("HttpOnly"):"TRUE", .sameSitePolicy:HTTPCookieStringPolicy.sameSiteStrict])
}
// END session cookie policy.

// BEGIN collector start policy (compiled directly by its regression test).
/// The collector's exit status when another copy holds its data folder (single_instance.py: ANOTHER_COPY_EXIT).
let bloomAnotherCopyExit:Int32=75
enum BloomCollectorStart{case url(URL),anotherCopy(Int?),failed}
/// The collector's first line: the dashboard's address (not always port 8765: another app may
/// hold it), or which process holds the data folder.
func bloomCollectorStart(_ line:Data)->BloomCollectorStart{
    guard let object=try? JSONSerialization.jsonObject(with:line) as? [String:Any] else{return .failed}
    if let value=object["url"] as? String,let url=URL(string:value){return .url(url)}
    guard object["error"] as? String=="another-copy" else{return .failed}
    let pid=object["pid"] as? Int
    return .anotherCopy(pid.flatMap{$0>0 ? $0:nil})
}
/// Seconds before the next quiet start after another copy held the data folder (each start
/// also waits up to 5 s for the lock), or nil once about a minute has passed.
func bloomAnotherCopyRetryDelay(_ attempt:Int)->Double?{
    let delays:[Double]=[2,5,10,20,20]
    return attempt>=0 && attempt<delays.count ? delays[attempt]:nil
}
func bloomAnotherCopyMessage(_ pid:Int?)->String{
    "Another BloomGauge is already running\(pid.map{" (process \($0))"} ?? ""). Quit it, then reopen BloomGauge."
}
/// The exit status, or -1 when a signal stopped the process.
func bloomExitStatus(_ process:Process)->Int32{process.terminationReason == .exit ? process.terminationStatus:-1}
// END collector start policy.

// BEGIN setup bridge policy (compiled directly by its regression test).
/// A command from the setup screen. Anything else, or any extra field, is ignored. "finish" is
/// the main setup button: Open at Login and the notification permission, as ticked.
struct BloomSetupCommand {
    let action:String
    let requestId:String
    let openAtLogin:Bool
    let notifications:Bool
    /// watch: the other Mac's Phone access origin and the name to show.
    let watchURL:String?
    let watchName:String?
    init?(_ value:Any){
        guard let body=value as? [String:Any],let action=body["action"] as? String,
              ["status","software-update","finish","move-to-applications","watch","stop-watching"].contains(action),
              let requestId=body["requestId"] as? String,UUID(uuidString:requestId) != nil else{return nil}
        func flag(_ key:String)->Bool?{
            guard let value=body[key],CFGetTypeID(value as CFTypeRef)==CFBooleanGetTypeID() else{return nil}
            return value as? Bool
        }
        if action=="finish" {
            guard Set(body.keys)==Set(["action","requestId","openAtLogin","notifications"]),
                  let login=flag("openAtLogin"),let notify=flag("notifications") else{return nil}
            openAtLogin=login;notifications=notify;watchURL=nil;watchName=nil
        } else if action=="watch" {
            guard Set(body.keys)==Set(["action","requestId","url","name"]),
                  let url=body["url"] as? String,let name=body["name"] as? String,url.count<=220,name.count<=48 else{return nil}
            openAtLogin=false;notifications=false;watchURL=url;watchName=name
        } else {
            guard Set(body.keys)==Set(["action","requestId"]) else{return nil}
            openAtLogin=false;notifications=false;watchURL=nil;watchName=nil
        }
        self.action=action;self.requestId=requestId
    }
}
/// System Settings → General → Software Update, and nothing else.
let bloomSoftwareUpdateURL=URL(string:"x-apple.systempreferences:com.apple.Software-Update-Settings.extension")!
func bloomLoginItemState(enabled:Bool,requiresApproval:Bool,preview:Bool)->String {
    preview ? "preview" : enabled ? "on" : requiresApproval ? "approval" : "off"
}
// END setup bridge policy.

// BEGIN move to applications (compiled directly by its regression test).
/// Where "Move and reopen" copies the app: /Applications when writable, else ~/Applications.
/// nil unless it is safe: the source is a .app outside both Applications folders, and the
/// destination is that bundle's name inside one of them (never the source, never above it).
func bloomMovePlan(source:String,home:String,canWrite:(String)->Bool)->(destination:String,folder:String)? {
    let source=(source as NSString).standardizingPath
    let name=(source as NSString).lastPathComponent
    guard name.hasSuffix(".app"),name.count>4,!name.contains("/"),name != ".app",!source.hasPrefix("/Applications/"),
          home.count>1,home.hasPrefix("/"),!source.hasPrefix(((home as NSString).standardizingPath)+"/Applications/") else{return nil}
    let folders=["/Applications",((home as NSString).standardizingPath)+"/Applications"]
    guard let folder=folders.first(where:canWrite) else{return nil}
    let destination=folder+"/"+name
    guard bloomMoveIsSafe(source:source,destination:destination) else{return nil}
    return (destination,folder)
}
/// The destination is a .app directly inside an Applications folder, and neither path contains
/// the other (so nothing is copied into itself or trashed from under the running app).
func bloomMoveIsSafe(source:String,destination:String)->Bool {
    let parent=(destination as NSString).deletingLastPathComponent
    guard destination.hasSuffix(".app"),destination.count>parent.count+5,parent.hasSuffix("/Applications"),
          source != destination,!source.hasPrefix(destination+"/"),!destination.hasPrefix(source+"/") else{return false}
    return true
}
/// The disk image's mount point, only when it is one (/Volumes/<name>): nothing else is ever ejected.
func bloomEjectableVolume(_ path:String?)->String? {
    guard let path=path,path.hasPrefix("/Volumes/"),path.count>"/Volumes/".count,!path.dropFirst("/Volumes/".count).contains("/") else{return nil}
    return path
}
/// /bin/sh's arguments for the reopen helper. The paths are positional arguments ($1, $2),
/// never spliced into the script, so no name can change what it runs. It waits for this
/// process to end (at most a minute); if it is still running (the quit was refused or slow)
/// it does nothing, so a second copy never opens; else it opens the copy (plain `open`: never
/// a second instance), then detaches the disk image if any.
func bloomReopenArguments(pid:Int32,destination:String,volume:String?)->[String] {
    let script="i=0; while kill -0 \"$1\" 2>/dev/null && [ \"$i\" -lt 60 ]; do sleep 1; i=$((i+1)); done; if kill -0 \"$1\" 2>/dev/null; then exit 0; fi; /usr/bin/open \"$2\"; if [ -n \"$3\" ]; then sleep 5; /usr/bin/hdiutil detach \"$3\" >/dev/null 2>&1 || true; fi"
    return ["-c",script,"bloom-reopen",String(pid),destination,volume ?? ""]
}
/// /bin/sh's arguments for Restart BloomGauge (1.60): wait for this process to end (at most
/// 3 minutes: the collector stops gracefully first), then open the same bundle. Still running
/// (the quit was refused): nothing opens. The path is a positional argument, never spliced in.
func bloomRelaunchArguments(pid:Int32,bundle:String)->[String] {
    let script="i=0; while kill -0 \"$1\" 2>/dev/null && [ \"$i\" -lt 180 ]; do sleep 1; i=$((i+1)); done; if kill -0 \"$1\" 2>/dev/null; then exit 0; fi; sleep 1; /usr/bin/open \"$2\""
    return ["-c",script,"bloom-relaunch",String(pid),bundle]
}
// END move to applications.

// BEGIN window title policy (compiled directly by its regression test).
/// A beta build's number from its bundled release notes ("bloom-1.36.64-beta45" is Beta 45), only when
/// the notes are for the version running, as release_notes.py checks. Personal and source builds: nil.
func bloomBetaNumber(notes:Data?,version:String?,channel:String?)->Int? {
    guard channel=="beta",let notes=notes,notes.count<=32768,
          let object=(try? JSONSerialization.jsonObject(with:notes)) as? [String:Any],
          let id=object["id"] as? String,let version=version,object["version"] as? String==version,
          let match=id.range(of:"(^|-)beta[1-9][0-9]{0,3}\\z",options:.regularExpression) else{return nil}
    return Int(id[match].drop(while:{!$0.isNumber}))
}
/// The window says which build is running, so the What's new card's version has context (Slack and
/// Andrew, Oct 1). Since 58 one version convention (Andrew, Oct 9): "BloomGauge 1.58" for 1.58.0,
/// "BloomGauge 1.58.1" for a hotfix, never a beta number; a beta channel's display name ("BloomGauge
/// Beta") shows as BloomGauge. A run without a release version shows the name. `beta` is ignored.
func bloomWindowTitle(name:String?,version:String?,beta:Int?=nil)->String {
    var app=name.flatMap{$0.isEmpty ? nil : $0} ?? "BloomGauge"
    if app.hasSuffix(" Beta"){app=String(app.dropLast(5))}
    guard let version=version,
          version.range(of:"\\A[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,4}\\z",options:.regularExpression) != nil else{return app}
    return "\(app) \(version.hasSuffix(".0") ? String(version.dropLast(2)) : version)"
}
/// About BloomGauge: the usual "Version 1.58.0 (15800)" on every build since 58 (Andrew, Oct 9).
func bloomAboutVersion(version:String,beta:Int?)->(application:String,build:String?) {
    return (version,nil)
}
// END window title policy.

// BEGIN close notice policy (compiled directly by its regression test).
let closeNoticeDefaultsKey="BloomCloseNoticeShown"
let bloomCloseNoticeTitle="BloomGauge is still running"
let bloomCloseNoticeText="Your Mac keeps earning, and BloomGauge keeps recording. Open it again from the flower icon in the menu bar."
enum BloomCloseNotice { case notification, menuBar }
/// Once, at the first close, never in the setup preview: a Mac notification when its banners
/// show, else the note under the menu bar icon (notifications off, quiet, or not yet allowed).
func bloomCloseNotice(shown:Bool,preview:Bool,banners:Bool)->BloomCloseNotice? {
    if shown || preview {return nil}
    return banners ? .notification : .menuBar
}
// END close notice policy.

// BEGIN quit confirmation policy (compiled directly by its regression test).
let bloomQuitAskTitle="Quit BloomGauge?"
let bloomQuitAskText="Your Mac keeps earning, but BloomGauge stops recording until you open it again."
let bloomQuitAskKeep="Keep running"
let bloomQuitAskQuit="Quit"
/// Whether BloomGauge's own Quit items ask first. Not in the setup preview, not when the local
/// service is already down (nothing is being recorded), not while a quit is under way, and not
/// with another sheet open on the window: a second ⌘Q then goes straight through.
func bloomQuitAsks(preview:Bool,collectorRunning:Bool,quitUnderway:Bool,sheetOpen:Bool)->Bool {
    return !preview && collectorRunning && !quitUnderway && !sheetOpen
}
// END quit confirmation policy.

// BEGIN appearance policy (compiled directly by its regression test).
let appearanceDefaultsKey = "BloomAppearance"
/// "light" or "dark" pins the app's appearance; anything else follows macOS.
func bloomAppearanceName(_ choice:String?)->NSAppearance.Name? {
    switch choice {
    case "light": return .aqua
    case "dark": return .darkAqua
    default: return nil
    }
}
// END appearance policy.

// BEGIN help link policy (compiled directly by its regression test).
func isBloomHelpLink(_ url:URL)->Bool {
    if url.absoluteString == "mailto:support@bloomgauge.io" {return true}
    // The public repository page (About and the one-time star card), exactly.
    if url.absoluteString == "https://github.com/andrew-serrao/bloomgauge" {return true}
    // Ben Buschmann's Darkbloom model scores, credited under Analysis > Network & time slots
    // (1.62): that one page, exactly.
    if url.absoluteString == "https://darkbloom.benbuschmann.com/" {return true}
    guard url.scheme == "https",url.user == nil,url.password == nil,url.port == nil,url.query == nil else{return false}
    if url.host == "darkbloom.slack.com" {return url.path == "/archives/C0C4HC8HZLN" && url.fragment == nil}
    // Darkbloom's own Slack invite (setup and Help & feedback; Andrew, Oct 4), exactly.
    if url.host == "join.slack.com" {return url.path == "/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ" && url.fragment == nil}
    // In-app Darkbloom setup: Darkbloom's Terms, and "Open again" for its sign-in page. The
    // coordinator's verification_uri is its console URL + "/link", else https://<its host>/link
    // (coordinator/api/device_auth.go): exactly these two, nothing wider.
    if url.host == "darkbloom.dev" {return url.path == "/terms.html" && url.fragment == nil}
    if ["https://console.darkbloom.dev/link","https://api.darkbloom.dev/link"].contains(url.absoluteString) {return true}
    // The website's pages on bloomgauge.io, and on bloomformac.com (the old host, which 301s
    // every page to the same path on bloomgauge.io), so older links keep opening.
    guard url.host == "bloomgauge.io" || url.host == "bloomformac.com" else{return false}
    // Two exact anchors: the release link, and the privacy notice's anonymous usage data section.
    return (["","/","/support","/privacy","/changelog","/beta/quickstart","/guide","/earnings"].contains(url.path) && url.fragment == nil) || (url.path == "/" && url.fragment == "release") || (url.path == "/privacy" && url.fragment == "feature-counts")
}
// END help link policy.

// BEGIN peer dashboard policy (compiled directly by its regression test).
/// The Tailscale Serve ports Phone access may use (remote.py allowed_port): 443 (no port in the
/// address), and 1024 to 65535 except Tailscale's own web interface (5252); the default 8443 and
/// 10000 are in that range. Never any other port.
func bloomPeerPort(_ url:URL)->Int? {
    let port=url.port ?? 443
    return port == 443 || ((1024...65535).contains(port) && port != 5252) ? port : nil
}
/// Another Mac's dashboard, at its Overview or (a phone-layout Glance row with a problem, beta
/// 56) its "Why not earning?", on a port Phone access may use.
func isBloomPeerDashboard(_ url:URL)->Bool {
    url.scheme == "https" && url.user == nil && url.password == nil && bloomPeerPort(url) != nil &&
    url.path == "/" && (url.query == "screen=overview" || url.query == "screen=why") && url.fragment == nil &&
    url.host?.range(of:"^[a-z0-9-]+\\.[a-z0-9-]+\\.ts\\.net$",options:.regularExpression) != nil
}
// END peer dashboard policy.

// BEGIN watch home policy (compiled directly by its regression test).
/// Watching another Mac (setup's flow C). The address is the Phone access origin My Macs
/// accepts (machines.py origin): its dashboard page is that origin + "/?screen=overview", and
/// only when isBloomPeerDashboard accepts it. The name is trimmed, 1 to 48 plain characters.
let watchHomeDefaultsKey="BloomWatchHome"
let bloomWatchBarHeight:CGFloat=30
let bloomWatchChangeTitle="Change"
func bloomWatchHeader(_ name:String)->String{"Watching \(name)"}
/// Shown in the peer area when its page can't load; the Change button stays, and home is kept
/// (the other Mac may be asleep or off Tailscale for a while).
func bloomWatchUnreachable(_ name:String)->String{"Can’t reach \(name). Keep it awake and on Tailscale."}
func bloomWatchHome(url:String,name:String)->(url:URL,name:String)? {
    let trimmed=name.trimmingCharacters(in:.whitespacesAndNewlines)
    guard !trimmed.isEmpty,trimmed.count<=48,trimmed.unicodeScalars.allSatisfy({$0.value>=32 && $0.value != 127}) else{return nil}
    var origin=url.trimmingCharacters(in:.whitespacesAndNewlines)
    guard origin.count<=220 else{return nil}
    if origin.hasSuffix("/") {origin.removeLast()}
    guard let dashboard=URL(string:origin+"/?screen=overview"),isBloomPeerDashboard(dashboard),dashboard.absoluteString==origin+"/?screen=overview" else{return nil}
    return (dashboard,trimmed)
}
/// The other Mac's page may only navigate on its own https origin (its host and port); anything
/// else is dropped (its help links open nowhere from here; they are a click away on that Mac).
func bloomPeerNavigationAllowed(_ url:URL,host:String,port:Int?)->Bool {
    url.scheme=="https" && url.user==nil && url.password==nil && port != nil && bloomPeerPort(url)==port && !host.isEmpty && url.host==host
}
// END watch home policy.
final class BloomPeerNavigation:NSObject,WKNavigationDelegate {
    let host:String
    let port:Int?
    /// The "Can't reach" label under the page (shown on a failed load, hidden once one works).
    let unreachable:NSTextField
    init(host:String,port:Int?,unreachable:NSTextField){self.host=host;self.port=port;self.unreachable=unreachable}
    func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void){
        guard let url=navigationAction.request.url,bloomPeerNavigationAllowed(url,host:host,port:port) else{decisionHandler(.cancel);return}
        decisionHandler(.allow)
    }
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!){unreachable.isHidden=true;webView.isHidden=false}
    func webView(_ webView:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){failed(webView,error)}
    func webView(_ webView:WKWebView,didFail navigation:WKNavigation!,withError error:Error){failed(webView,error)}
    /// A cancelled load (our own policy, or a new load replacing this one) is not unreachable.
    func failed(_ webView:WKWebView,_ error:Error){
        if (error as NSError).code == NSURLErrorCancelled {return}
        webView.isHidden=true;unreachable.isHidden=false
    }
}

// BEGIN share link policy (compiled directly by its regression test).
/// Add another Mac (phase A): the only thing the dashboard can hand to the macOS share sheet.
/// Static: no query, no IDs, no account or device details. lib/add-another-mac.ts and
/// native/add_another_mac.py hold the same link.
let bloomAddAnotherMacLink="https://bloomgauge.io/#release"
/// The page's Share… request: where its button is, in CSS pixels from the top left of the page's
/// window. Anything else, or any extra field, is ignored.
struct BloomShareCommand {
    let x:Double
    let y:Double
    let width:Double
    let height:Double
    init?(_ value:Any){
        guard let body=value as? [String:Any],Set(body.keys)==Set(["action","x","y","width","height"]),
              body["action"] as? String=="add-another-mac" else{return nil}
        func number(_ key:String)->Double?{
            guard let value=body[key],CFGetTypeID(value as CFTypeRef)==CFNumberGetTypeID(),
                  let number=(value as? NSNumber)?.doubleValue,number.isFinite,abs(number)<=100_000 else{return nil}
            return number
        }
        guard let x=number("x"),let y=number("y"),let width=number("width"),let height=number("height"),
              width>=0,height>=0 else{return nil}
        self.x=x;self.y=y;self.width=width;self.height=height
    }
}
/// That button in the web view's own coordinates (CSS pixels x page zoom; a flipped view counts
/// down from the top), kept inside the view. A button outside the view gets the top middle.
func bloomShareAnchor(_ command:BloomShareCommand,zoom:Double,bounds:CGRect,flipped:Bool)->CGRect {
    let scale=zoom.isFinite && zoom>0 ? zoom : 1
    var rect=CGRect(x:command.x*scale,y:command.y*scale,width:max(1,command.width*scale),height:max(1,command.height*scale))
    if !flipped {rect.origin.y=bounds.maxY-rect.maxY}
    let inside=rect.intersection(bounds)
    if inside.isNull || inside.width<1 || inside.height<1 {
        return CGRect(x:bounds.midX-0.5,y:flipped ? bounds.minY : bounds.maxY-1,width:1,height:1)
    }
    return inside
}
// END share link policy.

// BEGIN reputation refresh policy (compiled directly by its regression test).
// Uptime avoids wall-clock adjustments. Only an established, collector-accepted
// connection can trigger a reload; an expired/invalid login cannot loop.
struct ReputationAuthRefresh {
    private var healthySince:TimeInterval?
    private var lastHealthyAt:TimeInterval?
    private var lastAttemptAt:TimeInterval?
    private var armed=false

    mutating func reset(){self=Self()}
    mutating func shouldReload(status:String,now:TimeInterval,connected:Bool,visible:Bool,url:URL?)->Bool{
        guard connected else{reset();return false}
        guard let url=url,url.scheme=="https",url.host=="console.darkbloom.dev",
              url.port==nil || url.port==443,url.user==nil,url.password==nil else{return false}
        if status=="ok" {
            if let last=lastHealthyAt,now>=last,now-last<=45 {} else{healthySince=now}
            lastHealthyAt=now
            if let start=healthySince,now-start>=60 {armed=true}
            return false
        }
        healthySince=nil;lastHealthyAt=nil
        if status=="unmatched"{armed=false}
        guard status=="auth_required",armed,!visible else{return false}
        if let last=lastAttemptAt,now-last<30*60{return false}
        armed=false;lastAttemptAt=now
        return true
    }
}
// END reputation refresh policy.

// BEGIN menu bar glance policy (compiled directly by its regression test).
/// Show Status on Icon (status menu), on by default. Off, the icon stays the plain flower.
let menuBarGlanceDefaultsKey="BloomMenuBarGlance"
/// Show Earnings on Icon (status menu), on by default (Andrew, Oct 16): today's earnings as text
/// beside the flower. Off, the flower stands alone; the panel under it still shows the figure.
let menuBarEarningsDefaultsKey="BloomMenuBarEarnings"
/// The collector's glance (native/menubar_glance.py), carried by the notification relay's poll
/// reply. Anything unexpected is no glance. `icon` is a BloomMenuBarBadge raw value.
struct BloomGlance:Equatable {
    static let icons=["plain","alert","problem","paused"]
    let icon:String
    let title:String
    let pace:String?
    /// Overview's Today as the collector words it ("$1.84", "$0.061"); nil when it has no current figure.
    let today:String?
    init?(_ value:Any?){
        guard let body=value as? [String:Any],let icon=body["icon"] as? String,Self.icons.contains(icon),
              let title=(body["title"] as? String)?.trimmingCharacters(in:.whitespacesAndNewlines),!title.isEmpty else{return nil}
        let pace=(body["pace"] as? String)?.trimmingCharacters(in:.whitespacesAndNewlines) ?? ""
        let today=(body["today"] as? String)?.trimmingCharacters(in:.whitespacesAndNewlines) ?? ""
        self.icon=icon;self.title=String(title.prefix(80));self.pace=pace.isEmpty ? nil : String(pace.prefix(80))
        // Money text only, and never cut short: a figure that is not one reads as no figure.
        self.today=today.count<=16 && today.range(of:"^\\$[0-9][0-9,]*(\\.[0-9]+)?$",options:.regularExpression) != nil ? today : nil
    }
}
/// Polls in a row (15 s apart) without a glance before the last one is dropped: a collector
/// restart or a slow reply doesn't flash the icon, a stopped one doesn't leave a stale state.
let bloomGlanceMissLimit=3
func bloomNextGlance(_ current:BloomGlance?,misses:Int,reply:Any?)->(glance:BloomGlance?,misses:Int){
    if let next=BloomGlance(reply){return (next,0)}
    let missed=misses+1
    return (missed>=bloomGlanceMissLimit ? nil : current,missed)
}
/// The badge the icon draws: the glance's, while the person keeps Show Status on Icon.
func bloomGlanceIcon(_ glance:BloomGlance?,enabled:Bool)->String {enabled ? glance?.icon ?? "plain" : "plain"}
/// The icon's spoken name: "BloomGauge: Earning" (VoiceOver reads the image's description).
func bloomGlanceLabel(_ glance:BloomGlance?)->String {glance.map{"BloomGauge: \($0.title)"} ?? "BloomGauge"}
/// The icon's tooltip adds the pace: "BloomGauge: Earning · $0.061/hr · last job 2 min ago".
func bloomGlanceToolTip(_ glance:BloomGlance?)->String {
    ([bloomGlanceLabel(glance)]+[glance?.pace].compactMap{$0}).joined(separator:" · ")
}
/// The text beside the flower: today's earnings while the person keeps Show Earnings on Icon.
/// Nil without a glance or a current figure (the flower alone), never a guessed "$0.00".
func bloomGlanceEarnings(_ glance:BloomGlance?,enabled:Bool)->String? {enabled ? glance?.today : nil}
/// What VoiceOver reads for the icon once it carries text: the state, then the figure.
func bloomGlanceEarningsLabel(_ label:String,earnings:String?)->String? {earnings.map{"\(label), today \($0)"}}
// END menu bar glance policy.

// BEGIN outside alarm lifecycle policy (compiled directly by its regression test).
/// Lifecycle events the collector accepts at /api/lifecycle/native (Guardian outside alarm).
let bloomLifecycleEvents:Set<String>=["will-sleep","did-wake","will-power-off","will-quit"]
/// Why BloomGauge quits, for the outside alarm's last check-in: an update from Sparkle, or the
/// quit Apple event's kAEQuitReason; no reason (Cmd-Q, the menu, the Dock) is a person's Quit.
func bloomQuitReason(fromSparkle:Bool,appleEventReason:UInt32?)->String {
    if fromSparkle {return "update"}
    switch appleEventReason {
    case 0x72657374?,0x72727374?: return "restart"   // kAERestart 'rest', kAEShowRestartDialog 'rrst'
    case 0x73687574?,0x7273646e?: return "shutdown"  // kAEShutDown 'shut', kAEShowShutdownDialog 'rsdn'
    case 0x726c676f?,0x6c6f676f?: return "logout"    // kAEReallyLogOut 'rlgo', kAELogOut 'logo'
    default: return "user"
    }
}
// END outside alarm lifecycle policy.

// The console owns sign-in. Its authenticated requests remain in its WebKit
// session; only the reputation allowlist crosses to the loopback collector.
final class ReputationConnection: NSObject, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate, URLSessionTaskDelegate {
    let baseURL:URL
    let token:String
    var accountView:WKWebView?
    var accountWindow:NSWindow?
    var refreshTimer:Timer?
    var sequence=0
    var clearing=false
    var authRefresh=ReputationAuthRefresh()
    lazy var session=URLSession(configuration:.ephemeral,delegate:self,delegateQueue:nil)
    init(baseURL:URL,token:String){self.baseURL=baseURL;self.token=token;super.init()}
    func restore(){if UserDefaults.standard.bool(forKey:"BloomReputationConnected"){start(visible:false)}}
    func connect(){
        guard !clearing else{return}
        authRefresh.reset()
        UserDefaults.standard.set(true,forKey:"BloomReputationConnected")
        start(visible:true)
    }
    func start(visible:Bool){
        if accountView == nil {
            let config=WKWebViewConfiguration();config.websiteDataStore = .default()
            config.preferences.javaScriptCanOpenWindowsAutomatically=true
            config.userContentController.add(self,name:"bloomReputation")
            guard let path=Bundle.main.url(forResource:"reputation-bridge",withExtension:"js"),let script=try? String(contentsOf:path,encoding:.utf8) else{send(["status":"unavailable"]);return}
            config.userContentController.addUserScript(WKUserScript(source:script,injectionTime:.atDocumentStart,forMainFrameOnly:true))
            let view=WKWebView(frame:NSRect(x:0,y:0,width:1000,height:760),configuration:config)
            view.navigationDelegate=self;view.uiDelegate=self;accountView=view
            let window=NSWindow(contentRect:view.bounds,styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
            window.title="Connect Darkbloom — reputation and concurrency"
            window.isReleasedWhenClosed=false;window.contentView=view;window.center();accountWindow=window
            send(["status":"connecting"])
            view.load(URLRequest(url:URL(string:"https://console.darkbloom.dev/earn")!))
            refreshTimer=Timer.scheduledTimer(withTimeInterval:15,repeats:true){[weak self] _ in
                self?.accountView?.evaluateJavaScript("void window.__bloomRefreshReputation?.()",completionHandler:nil)
            }
        } else if visible {
            // Reload invokes the console's own auth refresh and provider query.
            accountView?.reload()
        }
        if visible{accountWindow?.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)}
    }
    func disconnect(){
        clearing=true;UserDefaults.standard.set(false,forKey:"BloomReputationConnected")
        authRefresh.reset()
        refreshTimer?.invalidate();refreshTimer=nil
        accountView?.stopLoading();accountView?.configuration.userContentController.removeScriptMessageHandler(forName:"bloomReputation")
        accountWindow?.orderOut(nil);accountWindow=nil;accountView=nil
        (NSApp.delegate as? AppDelegate)?.syncDockIcon()
        send(["status":"disconnected"])
        WKWebsiteDataStore.default().removeData(ofTypes:WKWebsiteDataStore.allWebsiteDataTypes(),modifiedSince:.distantPast){[weak self] in self?.clearing=false}
    }
    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage){
        guard message.name=="bloomReputation",message.webView === accountView,message.frameInfo.isMainFrame,
              let url=message.frameInfo.request.url,url.scheme=="https",url.host=="console.darkbloom.dev",url.port==nil || url.port==443,
              let body=message.body as? [String:Any] else{return}
        send(body)
    }
    func send(_ body:[String:Any]){
        sequence+=1;let sentSequence=sequence
        var payload=body;payload["sequence"]=sentSequence
        guard let data=try? JSONSerialization.data(withJSONObject:payload),data.count<=512*1024 else{return}
        var request=URLRequest(url:baseURL.appendingPathComponent("api/reputation/native"))
        request.httpMethod="POST";request.httpBody=data;request.timeoutInterval=10
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.setValue(token,forHTTPHeaderField:"X-Bloom-Native")
        session.dataTask(with:request){[weak self] data,response,error in
            guard let data=data,(response as? HTTPURLResponse)?.statusCode==200,
                  let result=try? JSONSerialization.jsonObject(with:data) as? [String:Any] else{return}
            DispatchQueue.main.async{
                guard let self=self,self.sequence==sentSequence else{return}
                let status=result["status"] as? String ?? "unavailable"
                let reload=self.authRefresh.shouldReload(status:status,now:ProcessInfo.processInfo.systemUptime,
                    connected:!self.clearing && self.accountView != nil && UserDefaults.standard.bool(forKey:"BloomReputationConnected"),
                    visible:self.accountWindow?.isVisible ?? false,url:self.accountView?.url)
                if status=="ok"{self.accountWindow?.orderOut(nil);(NSApp.delegate as? AppDelegate)?.syncDockIcon()}
                // Let the official console renew its own session. Do not read
                // credentials, foreground a window, or touch provider control.
                if reload{self.accountView?.reload()}
            }
        }.resume()
    }
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,completionHandler:@escaping (URLRequest?)->Void){completionHandler(nil)}
    func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void){
        guard let url=navigationAction.request.url else{decisionHandler(.cancel);return}
        // HTTPS auth frames may belong to Privy or the user's selected identity
        // provider. Only the exact console main-frame origin has a data bridge.
        if navigationAction.targetFrame?.isMainFrame==true,url.scheme=="https",url.host != "console.darkbloom.dev"{
            NSWorkspace.shared.open(url);decisionHandler(.cancel);return
        }
        decisionHandler(url.scheme=="https" || url.absoluteString=="about:blank" ? .allow : .cancel)
    }
    func webView(_ webView:WKWebView,createWebViewWith configuration:WKWebViewConfiguration,for navigationAction:WKNavigationAction,windowFeatures:WKWindowFeatures)->WKWebView?{
        // Email sign-in stays in the official console. Open help/other tabs in
        // the default browser without handing them the reputation bridge.
        if let url=navigationAction.request.url,url.scheme=="https"{NSWorkspace.shared.open(url)}
        return nil
    }
    func webView(_ webView:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){send(["status":"unavailable"])}
}
@main
struct BloomApplication {
    static func main() {
        let app=NSApplication.shared
        let delegate=AppDelegate()
        app.delegate=delegate
        withExtendedLifetime(delegate){app.run()}
    }
}

/// Auto temperature follows this Mac (System Settings › Language & Region › Temperature, else
/// the region's usual unit). The page can't see it: its language is the app's (English, US).
func bloomMacTemperatureUnit()->String{
    if let unit=UserDefaults.standard.string(forKey:"AppleTemperatureUnit"){return unit=="Fahrenheit" ? "F" : "C"}
    return Locale.current.measurementSystem == .us ? "F" : "C"
}
func bloomTemperatureScript()->WKUserScript{
    WKUserScript(source:"window.__bloomMacTemperatureUnit='\(bloomMacTemperatureUnit())'",injectionTime:.atDocumentStart,forMainFrameOnly:true)
}
