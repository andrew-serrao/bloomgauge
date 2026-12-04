"""The Mac side of the menu bar panel (1.62; Andrew, Oct 16: click the flower for earnings, quick
model changes, stop and restart): native/MenuBarPanel.swift (the popover and its policy), App.swift
(the flower's click, the status menu kept for right click, the earnings text beside the flower),
and that the page (components/dashboard/menubar-panel.tsx) and the app say the same things to
each other. The policy is compiled and run where a Swift compiler is present; the wiring is read
from the source everywhere."""

import calendar
import json
import os
import pathlib
import re
import shutil
import subprocess
import time
import unittest

import menubar_glance as mg
from swift_harness import compile_swift

NATIVE = pathlib.Path(__file__).resolve().parent
ROOT = NATIVE.parent
APP = (NATIVE / 'App.swift').read_text()
PANEL = (NATIVE / 'MenuBarPanel.swift').read_text()
PAGE = (ROOT / 'components' / 'dashboard' / 'menubar-panel.tsx').read_text()
NOW = calendar.timegm((2026, 10, 16, 17, 40, 20))
THIS_HOUR = calendar.timegm((2026, 10, 16, 17, 0, 0))
CHICAGO = 'CST6CDT,M3.2.0,M11.1.0'  # Oct 16: UTC-5, so local midnight is 05:00 UTC


def setUpModule():
    global saved_tz
    saved_tz = os.environ.get('TZ')
    os.environ['TZ'] = CHICAGO
    time.tzset()


def tearDownModule():
    if saved_tz is None:
        os.environ.pop('TZ', None)
    else:
        os.environ['TZ'] = saved_tz
    time.tzset()


def block(source, name):
    body = source.split('// BEGIN %s' % name)[1].split('// END %s.' % name)[0]
    return body[body.index('\n') :]


def reply(today):
    """The collector's glance (menubar_glance.py) when Overview's Today is `today` dollars."""
    snapshot = {
        'at': NOW - 0.4,
        'provider': {'online': True},
        'earnings': {'status': 'ok'},
        'monitor': {
            'status': 'ok',
            'hours': [] if today is None else [{'at': THIS_HOUR, 'usd': today}],
        },
        'pulse': {
            'status': 'live',
            'windows': {'1800': {'ratePerHour': 0.061}, '300': {'ratePerHour': 0.061}},
        },
    }
    verdict = {'code': 'earning', 'reasons': [], 'minutes': None, 'lastJobAt': None}
    return mg.glance(verdict, None if today is None else snapshot, NOW)


class PageAndAppTests(unittest.TestCase):
    def test_the_page_sends_exactly_what_the_app_reads(self):
        union = PAGE.split('type HostMessage =')[1].split(';')[0]
        sent = set(re.findall(r"type: '(\w+)'", union))
        init = PANEL.split('init?(_ value:Any?){')[1].split('\n    }\n')[0]
        read = set(re.findall(r'case "(\w+)":', init))
        self.assertEqual(sent, {'ready', 'open', 'menu', 'close', 'size'})
        self.assertEqual(sent, read)
        self.assertIn('window.webkit?.messageHandlers?.bloomMenubar', PAGE)
        # Escape is the page's own (the Confirm bar first, then `close`), so it is not passed on to the
        # popover, which would close the whole panel on the same key.
        self.assertIn("if (event.key !== 'Escape') return;\n      event.preventDefault();", PAGE)
        self.assertIn('let bloomPanelHandlerName="bloomMenubar"', PANEL)
        # The page's size message carries `height`, in points.
        self.assertIn("tell({ type: 'size', height })", PAGE)
        self.assertIn('body["height"]', init)

    def test_the_app_tells_the_page_when_it_is_on_screen_and_the_page_listens(self):
        self.assertIn('window.bloomPanel = {', PAGE)
        self.assertIn('visible(on) {', PAGE)
        self.assertIn(
            'func bloomPanelVisibleScript(_ shown:Bool)->String {"window.bloomPanel&&window.bloomPanel.visible(\\(shown))"}',
            PANEL,
        )
        # Told on every open and close, when the page says it is ready, and when it has loaded.
        self.assertIn('tellPage(visible: true)', PANEL)
        closed = PANEL.split('func closed() {')[1].split('\n    }\n')[0]
        self.assertIn('tellPage(visible: false)', closed)
        # A close the popover ends by itself (a click outside) is stamped when it begins, and told to the
        # page when it has ended, unless the panel was opened again in between.
        will_close = PANEL.split('func popoverWillClose(_ notification: Notification) {')[1].split(
            '\n    }\n'
        )[0]
        self.assertIn('closedAt = ProcessInfo.processInfo.systemUptime', will_close)
        self.assertIn(
            'func popoverDidClose(_ notification: Notification) { if !popover.isShown && !rescuing { closed() } }',
            PANEL,
        )
        close = PANEL.split('func close() {')[1].split('\n    }\n')[0]
        self.assertIn('popover.close()', close)
        self.assertIn('closed()', close)  # not left to the delegate: a closed panel reads nothing
        # isShown counts the moment the panel is out for the rescue as open: the page is not told "hidden" then.
        self.assertIn('case .ready:\n            tellPage(visible: isShown)', PANEL)
        self.assertIn(
            'func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { tellPage(visible: isShown) }',
            PANEL,
        )

    def test_the_page_is_one_of_the_two_the_local_build_makes(self):
        self.assertTrue((ROOT / 'menubar.html').is_file())
        self.assertIn('let bloomPanelPath="/menubar.html"', PANEL)
        config = (ROOT / 'vite.local.config.ts').read_text()
        self.assertIn("menubar: fileURLToPath(new URL('menubar.html', import.meta.url))", config)
        self.assertIn("outDir: 'dist/local'", config)  # build-app.sh copies dist/local whole

    def test_the_panel_is_built_into_the_app(self):
        build = (NATIVE / 'build-app.sh').read_text()
        swiftc = [
            line for line in build.splitlines() if '/usr/bin/swiftc' in line and 'App.swift' in line
        ]
        self.assertEqual(len(swiftc), 1)
        self.assertIn('"$project_dir/native/MenuBarPanel.swift"', swiftc[0])


class PanelSourceTests(unittest.TestCase):
    def test_it_hears_only_its_own_page_and_loads_nothing_else(self):
        handler = PANEL.split(
            'func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {\n        guard'
        )[1]
        guard = handler.split('else { return }')[0]
        for check in (
            'message.name == bloomPanelHandlerName',
            'message.webView === webView',
            'message.frameInfo.isMainFrame',
            'bloomPanelOwnsURL(message.frameInfo.request.url, collector: address())',
            'let command = BloomPanelMessage(message.body)',
        ):
            self.assertIn(check, guard)
        self.assertIn(
            'decisionHandler(bloomPanelOwnsURL(navigationAction.request.url, collector: address()) ? .allow : .cancel)',
            PANEL,
        )
        # The page's own request, from the collector's address only.
        self.assertEqual(PANEL.count('view.load(URLRequest(url: page))'), 1)
        self.assertIn(
            'guard let page = bloomPanelURL(address()), button.window != nil else { return false }',
            PANEL,
        )

    def test_it_shares_the_dashboards_session_and_keeps_no_timer_of_its_own(self):
        # The window's own data store: the session cookie (the page's requests act) and the saved theme.
        self.assertIn('configuration.websiteDataStore = dataStore', PANEL)
        self.assertIn('dataStore:webView.configuration.websiteDataStore', APP)
        # The handler is held through a weak proxy, so the panel can be let go.
        self.assertIn(
            'configuration.userContentController.add(BloomPanelMessageProxy(self), name: bloomPanelHandlerName)',
            PANEL,
        )
        self.assertIn('weak var target: WKScriptMessageHandler?', PANEL)
        # Nothing here runs while the panel is closed: no timer, no request, no observer. (The two
        # listeners, for a click in another app and for one in the app's own other windows, exist only
        # between an open and the close.)
        for word in ('Timer', 'URLSession', 'NotificationCenter', 'nativeRequest'):
            self.assertNotIn(word, PANEL)
        self.assertEqual(PANEL.count('NSEvent.addGlobalMonitorForEvents'), 1)
        self.assertEqual(PANEL.count('NSEvent.addLocalMonitorForEvents'), 1)
        watch = PANEL.split('func watchOutsideClicks() {')[1].split('\n    }\n')[0]
        self.assertIn('guard outsideClick == nil else { return }', watch)
        # Mouse-downs only (no key events), for both listeners.
        self.assertEqual(watch.count('[.leftMouseDown, .rightMouseDown, .otherMouseDown]'), 2)
        self.assertIn('bloomOutsideClickCloses(sinceShown:', watch)
        self.assertIn('self.close(because: "click outside")', watch)
        # A click in the app's own windows closes it, unless it is in the panel or in a window that cannot
        # be the main one (the status bar's, a menu); the event goes on to the window either way.
        self.assertIn('bloomLocalClickCloses(sinceShown:', watch)
        self.assertIn(
            'inPanel: window === self.popoverWindow, mainCapable: window.canBecomeMain) else { return event }',
            watch,
        )
        self.assertIn(
            'self.close(because: "click in the dashboard")\n            return event', watch
        )
        closed = PANEL.split('func closed() {')[1].split('\n    }\n')[0]
        self.assertIn('stopWatchingOutsideClicks()', closed)
        stop = PANEL.split('func stopWatchingOutsideClicks() {')[1].split('\n    }\n')[0]
        self.assertEqual(stop.count('NSEvent.removeMonitor(monitor)'), 2)
        self.assertIn('outsideClick = nil', stop)
        self.assertIn('insideClick = nil', stop)
        shown = PANEL.split(
            'func show(from button: NSStatusBarButton, activating: Bool) -> Bool {'
        )[1]
        self.assertIn('watchOutsideClicks()', shown.split('\n    }\n')[0])

    def test_a_click_on_the_panel_acts_at_once_and_a_sessions_panel_closes_only_by_the_apps_own_rules(
        self,
    ):
        self.assertIn(
            'override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }', PANEL
        )
        # A session's panel (no activation) is not a transient popover: that closes itself when it loses key,
        # and macOS 27 gives key to the dashboard about half a second after a click (the Oct 16 log: the panel
        # flashed and went). It is not animated either: isShown stays true through an animated close, so a
        # click then found it open. Where the app activates first (before macOS 27) it is the usual transient
        # popover, as before. Set at each show, before the popover appears.
        code = '\n'.join(l for l in PANEL.splitlines() if not l.strip().startswith('//'))
        self.assertEqual(
            code.count('popover.behavior = '), 1
        )  # set once, in show (popoverShouldClose reads it)
        self.assertIn('popover.behavior = activating ? .transient : .applicationDefined', code)
        self.assertIn('popover.animates = activating', code)
        self.assertNotIn('.semitransient', code)
        shown = PANEL.split(
            'func show(from button: NSStatusBarButton, activating: Bool) -> Bool {'
        )[1].split('\n    }\n')[0]
        self.assertLess(shown.index('popover.behavior ='), shown.index('popover.show(relativeTo:'))
        self.assertLess(shown.index('popover.animates ='), shown.index('popover.show(relativeTo:'))
        # Keys (Escape) reach the page only while the app is active, so a click that opens the panel
        # activates it, once, and a macOS 27 session's does not (activating moves the focus, and the
        # system then ends the session: the panel closed as it opened).
        self.assertEqual(PANEL.count('NSApp.activate(ignoringOtherApps: true)'), 1)
        self.assertIn('if activating { NSApp.activate(ignoringOtherApps: true) }', PANEL)
        self.assertIn('view.window?.makeFirstResponder(view)', PANEL)

    def test_a_panel_open_and_not_on_screen_is_shown_again_as_an_accessory_app(self):
        # Another app's full-screen Space (Andrew, Oct 17, macOS 27.0.1): the panel was open as far as AppKit
        # could tell and nothing was drawn, and Apple's forums say an app with a Dock icon cannot draw there.
        # A session's panel (no activation) is looked at once it has settled; if AppKit says it is neither on the
        # active Space nor seen, the app becomes an accessory app for as long as the panel is open and the panel
        # is shown again, after a wait that grows; when no try is left, the status menu opens in its place.
        shown = PANEL.split(
            'func show(from button: NSStatusBarButton, activating: Bool) -> Bool {'
        )[1].split('\n    }\n')[0]
        self.assertIn('if !activating { checkOnScreen(rescueGeneration) }', shown)
        self.assertEqual(shown.count('rescueGeneration += 1'), 1)
        self.assertIn('rescueAttempt = 0', shown)
        self.assertIn('rescueDoubted = false', shown)
        check = PANEL.split(
            'func checkOnScreen(_ generation: Int, gap: TimeInterval = bloomPanelRescueCheckGap) {'
        )[1].split('\n    }\n')[0]
        self.assertIn('later(gap, generation)', check)
        # The look: seen is left alone; not seen and not on the active Space is rescued; on the active Space
        # and not seen gets one more look (after bloomPanelRescueDoubtGap) before it is.
        self.assertIn(
            'bloomPanelLook(onActiveSpace: window.isOnActiveSpace, visible: window.occlusionState.contains(.visible), everySpace: self.rescueAttempt > 0, doubted: self.rescueDoubted)',
            check,
        )
        self.assertIn('case .drawn:\n                return', check)
        self.assertIn(
            'case .doubt:\n                self.rescueDoubted = true\n                self.checkOnScreen(generation, gap: bloomPanelRescueDoubtGap)',
            check,
        )
        self.assertIn('case .rescue:\n                self.rescueAttempt += 1', check)
        self.assertIn(
            'guard let settle = bloomPanelRescueSettle(attempt: self.rescueAttempt) else {', check
        )
        self.assertIn(
            'self.close(because: "not on screen")\n                    self.openMenu()', check
        )
        self.assertIn('self.showAgain(after: settle, generation: generation)', check)
        self.assertNotIn('bloomPanelOnScreen', PANEL)
        # Every wait is dropped when the panel was opened or closed since: each open and close counts one.
        later = PANEL.split('func later(')[1].split('\n    }\n')[0]
        self.assertIn('DispatchQueue.main.asyncAfter(deadline: .now() + seconds)', later)
        self.assertIn(
            'guard let self = self, self.rescueGeneration == generation else { return }', later
        )
        closed = PANEL.split('func closed() {')[1].split('\n    }\n')[0]
        self.assertIn('rescueGeneration += 1', closed)
        self.assertIn('rescuing = false', closed)
        self.assertLess(closed.index('undoWindow?()'), closed.index('restoreActivationPolicy()'))
        self.assertLess(closed.index('restoreActivationPolicy()'), closed.index('didClose?()'))
        # The app becomes an accessory app in one place, never before a check failed, only if it was not
        # one, and goes back to what it was when the panel closes.
        code = '\n'.join(l for l in PANEL.splitlines() if not l.strip().startswith('//'))
        self.assertEqual(code.count('setActivationPolicy('), 2)
        self.assertEqual(code.count('_ = NSApp.setActivationPolicy(.accessory)'), 1)
        self.assertEqual(code.count('_ = NSApp.setActivationPolicy(before)'), 1)
        self.assertNotIn('setActivationPolicy(.accessory)', APP)
        # The launch's own (regular) and the Dock icon's (syncDockIcon: accessory with no window open).
        self.assertEqual(APP.count('setActivationPolicy('), 2)
        self.assertIn('_ = NSApp.setActivationPolicy(want)', APP)
        self.assertIn('if let panel=panel, panel.policyBefore != nil { panel.policyBefore=want; return }', APP)
        again = PANEL.split('func showAgain(after settle: TimeInterval, generation: Int) {')[
            1
        ].split('\n    }\n')[0]
        # No flower to hang the panel from at the start of a try: closed for good, the menu asked for.
        self.assertIn(
            'guard let button = flower, button.window != nil else {\n            close(because: "the flower is gone")\n            openMenu()\n            return\n        }',
            again,
        )
        self.assertIn('if policyBefore == nil && NSApp.activationPolicy() != .accessory {', again)
        self.assertIn('policyBefore = NSApp.activationPolicy()', again)
        # Out for the wait: still open (isShown), not closed (no page told, no policy given back). Out first,
        # then the policy: a close the policy change makes on its own must find the panel out already.
        self.assertIn('rescuing = true', again)
        self.assertIn('if popover.isShown { popover.close() }', again)
        self.assertNotIn('self.close(', again)
        self.assertLess(
            again.index('rescuing = true'), again.index('_ = NSApp.setActivationPolicy(.accessory)')
        )
        self.assertLess(
            again.index('if popover.isShown { popover.close() }'),
            again.index('_ = NSApp.setActivationPolicy(.accessory)'),
        )
        # The page's last height (it may have sent one while the panel was out) is the size it comes back at.
        self.assertIn(
            'self.popover.contentSize = NSSize(width: bloomPanelWidth, height: bloomPanelHeight(self.height, screen: button.window?.screen?.visibleFrame.height))',
            again,
        )
        self.assertLess(
            again.index('self.popover.contentSize ='), again.index('self.popover.show(relativeTo:')
        )
        self.assertIn(
            'self.popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)', again
        )
        self.assertIn('self.joinEverySpace(self.popoverWindow)', again)
        self.assertIn('self.checkOnScreen(generation)', again)
        # A flower that is gone or a panel that does not show again: closed for good (policy back), menu.
        self.assertEqual(again.count('self.closed()\n                self.openMenu()'), 2)
        restore = PANEL.split('func restoreActivationPolicy() {')[1].split('\n    }\n')[0]
        self.assertIn('guard let before = policyBefore else { return }', restore)
        self.assertIn('policyBefore = nil', restore)
        self.assertEqual(PANEL.count('restoreActivationPolicy()'), 2)  # its definition and closed()
        # While it is out the panel still counts as open: the flower's click, the page and a click outside
        # close it, and a session the system ends within the first second does not (bloomSessionEnd).
        self.assertIn('var isShown: Bool { popover.isShown || rescuing }', PANEL)
        close = PANEL.split('func close() {')[1].split('\n    }\n')[0]
        self.assertIn('guard popover.isShown || rescuing else { return }', close)
        self.assertIn('if popover.isShown { popover.close() }', close)
        because = PANEL.split('func close(because why: String) {')[1].split('\n    }\n')[0]
        self.assertIn('guard popover.isShown || rescuing else { return }', because)
        watch = PANEL.split('func watchOutsideClicks() {')[1].split('\n    }\n')[0]
        self.assertEqual(watch.count('guard let self = self, self.isShown'), 2)
        # The popover's window joins every Space, and is put back as it was.
        join = PANEL.split('func joinEverySpace(_ window: NSWindow?) {')[1].split('\n    }\n')[0]
        # Apple DTS's four, set whole (none of the window's own beside them, some pairs exclude each other).
        self.assertIn(
            'window.collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary, .stationary]',
            join,
        )
        self.assertNotIn('behavior.insert(', join)
        self.assertIn('window.level = .screenSaver', join)
        # Put back as the window was, and a different window than the raised one is put back first.
        self.assertIn('if raisedWindow !== window {', join)
        self.assertLess(join.index('undoWindow?()'), join.index('undoWindow = { [weak window] in'))
        self.assertIn('undoWindow = { [weak window] in', join)
        self.assertIn('window?.level = level', join)
        self.assertIn('window?.collectionBehavior = behavior', join)
        self.assertIn('weak var raisedWindow: NSWindow?', PANEL)
        self.assertIn('raisedWindow = nil', closed)
        # What the log says about where the panel is drawn (each show and each look), and no screen-capture
        # API to find out.
        look = PANEL.split('func checkOnScreen(')[1].split('\n    }\n')[0]
        self.assertIn('BloomPanelTrace.screenState(window)', look)
        self.assertIn('BloomPanelTrace.screenState(popoverWindow)', PANEL)
        self.assertIn('BloomPanelTrace.screenState(self.popoverWindow)', PANEL)
        for word in (
            'CGWindowList',
            'CGDisplayStream',
            'ScreenCaptureKit',
            'CGPreflightScreenCaptureAccess',
            'CGRequestScreenCaptureAccess',
        ):
            self.assertNotIn(word, PANEL + APP)

    def test_the_log_says_what_a_click_and_the_panel_did_and_nothing_private(self):
        self.assertIn('import os', PANEL)
        self.assertIn(
            'static let logger=Logger(subsystem:"local.bloom.dashboard",category:"panel")', PANEL
        )
        self.assertIn(
            'static func note(_ text:String){logger.notice("\\(text,privacy:.public)")}', PANEL
        )
        # Every line goes through note, at the default level (kept by the unified log), public.
        self.assertNotIn('.debug(', PANEL)
        self.assertNotIn('.info(', PANEL)
        self.assertNotIn('privacy:.private', PANEL)
        # What the lines carry: windows, rectangles, flags, timings, who closed it. Never the page.
        trace = [l for l in (PANEL + APP).splitlines() if 'BloomPanelTrace.note(' in l]
        self.assertGreaterEqual(len(trace), 8)
        for line in trace:
            for word in (
                'webView.url',
                'evaluateJavaScript',
                'cookie',
                'localURL',
                'address()',
                'message.body',
            ):
                self.assertNotIn(word, line)
        # Why the panel closed, for each way it can: the log names who asked.
        for why in (
            'because: "click outside"',
            'because: "click in the dashboard"',
            'because: "page failed"',
            'because: "collector stopped"',
            'because: "its page asked to open the dashboard"',
            'because: "its page asked for the menu"',
        ):
            self.assertIn(why, PANEL)
        for why in (
            'because:"a click on the flower"',
            'because:"the status menu opened"',
            'because:"the system ended the session"',
        ):
            self.assertIn(why, APP)

    def test_the_page_failing_gives_way_to_the_status_menu(self):
        self.assertEqual(
            PANEL.count('if (error as NSError).code != NSURLErrorCancelled { failed() }'), 2
        )
        failed = PANEL.split('func failed() {')[1].split('\n    }\n')[0]
        self.assertIn(
            'guard isShown else { return }', failed
        )  # also while the panel is out for the rescue
        self.assertIn('close(because: "page failed")\n        openMenu()', failed)
        self.assertNotIn('DispatchQueue', failed)  # the app opens the menu from the run loop
        # A page whose process stopped loads again at once when open, else on the next open.
        died = PANEL.split('func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {')[1]
        self.assertIn('loaded = nil', died)
        self.assertIn('guard isShown, let page = bloomPanelURL(address()) else { return }', died)

    def test_the_page_can_open_the_dashboard_the_menu_or_close_itself(self):
        send = PANEL.split('switch command {')[1].split('\n        }\n    }\n')[0]
        self.assertIn(
            'case .open:\n            close(because: "its page asked to open the dashboard")\n            openDashboard()',
            send,
        )
        # The menu opens once the panel has gone; the app opens it from the next turn of the run loop
        # (showStatusMenu), so the panel hands over at once and uses no main-queue block for it.
        menu = send.split('case .menu:')[1].split('case .close:')[0]
        self.assertIn('close(because: "its page asked for the menu")\n            openMenu()', menu)
        self.assertNotIn('DispatchQueue', menu)
        # The flower's light, after the open, and the one wait the check that the panel is drawn runs on.
        self.assertEqual(PANEL.count('DispatchQueue'), 2)
        self.assertIn(
            'case .close:\n            closeReason = "its page asked to close"\n            popover.performClose(nil)',
            send,
        )
        self.assertIn('popover.contentSize = NSSize(width: bloomPanelWidth, height: height)', send)


class FlowerSourceTests(unittest.TestCase):
    def test_the_flower_opens_the_panel_and_a_right_click_the_status_menu(self):
        self.assertIn(
            'if setupPreview {statusItem?.menu=statusMenu} else {installFlowerClick();installFlowerSessions()}',
            APP,
        )
        install = APP.split('func installFlowerClick(){')[1].split('\n    }\n')[0]
        for check in (
            'button.target=self',
            'button.action=#selector(flowerClicked)',
            '_=button.sendAction(on:[.leftMouseUp,.rightMouseUp])',
        ):
            self.assertIn(check, install)
        # The button's action and (macOS 27) the status item's session both end in flowerClick.
        self.assertIn('@objc func flowerClicked(_ sender:Any?){flowerClick(route:.action)}', APP)
        began = APP.split('func flowerSessionBegan(_ session:NSObject){')[1].split('\n    }\n')[0]
        self.assertIn('flowerSession=session', began)
        self.assertIn('flowerSessionAt=ProcessInfo.processInfo.systemUptime', began)
        self.assertIn('flowerClick(route:.session)', began)
        click = APP.split('func flowerClick(route:BloomFlowerRoute){')[1].split('\n    }\n')[0]
        self.assertIn('guard let home=statusItem?.button else{return}', click)
        self.assertIn('flowerSeenAt=now', click)
        self.assertIn(
            'event?.type == .rightMouseUp || event?.type == .rightMouseDown || event?.modifierFlags.contains(.control) == true',
            click,
        )
        self.assertIn(
            'let available = !quitting && collector?.isRunning == true && bloomPanelURL(localURL) != nil',
            click,
        )
        self.assertIn(
            'let step=bloomFlowerStep(route:route,actedBy:flowerActedBy,sinceActed:now-flowerActedAt,menu:wantsMenu,available:available,',
            click,
        )
        self.assertIn(
            'shown:panel?.isShown == true,sinceClose:panel?.sinceClose ?? .infinity)', click
        )
        # One click that arrives by two routes acts once; the second is that click, and acts on nothing.
        self.assertIn('case .duplicate: break', click)
        self.assertIn(
            'case .menu: flowerActedAt=now;flowerActedBy=route;panel?.close(because:"the status menu opened");endFlowerSession();showStatusMenu()',
            click,
        )
        self.assertIn(
            'case .close: flowerActedAt=now;flowerActedBy=route;panel?.close(because:"a click on the flower")',
            click,
        )
        # The click that is ignored (the one that closed the panel) is not an action either.
        self.assertIn('case .ignore: break', click)
        # Open: from the flower that was clicked, and no activation while a macOS 27 session is installed.
        # No panel to show (it refuses, or the flower is off screen): the status menu, as before.
        self.assertIn(
            'if !shown.show(from:clickedFlower(event) ?? home,activating:flowerSessions == nil) {endFlowerSession();showStatusMenu()}',
            click,
        )
        # A session that no panel holds open is cancelled, whichever way the click went.
        self.assertIn(
            'if route == .session && !bloomSessionWanted(step:step,shown:panel?.isShown == true) {endFlowerSession()}',
            click,
        )
        landed = APP.split('func clickedFlower(_ event:NSEvent?)->NSStatusBarButton? {')[1].split(
            '\n    }\n'
        )[0]
        # The window that holds the mouse, among the event's and the app's (a session's click can come
        # with no event), with a status button in it.
        self.assertIn('let mouse=NSEvent.mouseLocation', landed)
        self.assertIn(
            'for window in [event?.window].compactMap({$0})+NSApp.windows where bloomClickLandedIn(windowFrame:window.frame,mouse:mouse) {',
            landed,
        )
        self.assertIn(
            'if let button=bloomStatusButton(in:window.contentView) {return button}', landed
        )
        self.assertIn('return nil', landed)
        # The click's line is short: the route, the step and the panel's timings, no other app, mouse or display.
        line = [l for l in click.splitlines() if 'BloomPanelTrace.note("click by' in l]
        self.assertEqual(len(line), 1)
        for word in ('front=', 'keyWindow=', 'event=', 'mouse=', 'screens=', 'flower='):
            self.assertNotIn(word, line[0])

    def test_a_request_to_reopen_just_after_a_click_on_the_flower_is_not_the_window_wanted(self):
        self.assertIn(
            'func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool{reopenRequested(hasVisibleWindows:flag)}',
            APP,
        )
        reopen = APP.split('func reopenRequested(hasVisibleWindows flag:Bool)->Bool {')[1].split(
            '\n    }\n'
        )[0]
        # A request just after a click on the flower is left alone. One with no click behind it yet waits
        # a moment for one (it can reach the app first), then brings the window forward unless one came.
        self.assertIn('let asked=ProcessInfo.processInfo.systemUptime', reopen)
        self.assertIn('let since=asked-flowerSeenAt', reopen)
        self.assertIn('if bloomReopenFollowsFlower(sinceFlower:since) {', reopen)
        self.assertIn(
            'DispatchQueue.main.asyncAfter(deadline:.now()+bloomReopenSettleGap){[weak self] in',
            reopen,
        )
        self.assertIn('guard let self=self,!self.quitting else{return}', reopen)
        self.assertIn('if self.flowerSeenAt >= asked {', reopen)
        self.assertEqual(reopen.count('showDashboard()'), 1)
        # The window is the app's to show: neither way leaves it to the system's own handling of a reopen.
        self.assertEqual(reopen.count('return false'), 2)
        self.assertNotIn('return true', reopen)
        # Everything else that brings the window forward is unchanged.
        self.assertIn('@objc func showDashboard(){', APP)
        self.assertIn(
            'window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true)', APP
        )

    def test_the_status_menu_pops_up_under_the_flower_from_the_run_loop(self):
        # Never from a main-queue block: a chosen Quit waits in a nested loop for a reply that comes
        # back through the main queue (the Oct 15 hang, see relaunchBloomGauge).
        show = APP.split('func showStatusMenu(){')[1].split('\n    }\n')[0]
        self.assertIn('Timer.scheduledTimer(withTimeInterval:0,repeats:false)', show)
        self.assertIn('self?.popStatusMenu()', show)
        self.assertNotIn('DispatchQueue', show)
        pop = APP.split('func popStatusMenu(){')[1].split('\n    }\n')[0]
        self.assertIn(
            'guard let button=statusItem?.button,button.window != nil,let menu=statusMenu else{return}',
            pop,
        )
        self.assertIn(
            'menu.popUp(positioning:nil,at:NSPoint(x:0,y:button.isFlipped ? button.bounds.maxY+4 : -4),in:button)',
            pop,
        )
        # The menu is never put on the status item (a menu there would take every click from the
        # panel), and nothing else pops it up: only the run-loop turn above.
        self.assertNotIn('performClick', pop)
        self.assertEqual(APP.count('popStatusMenu()'), 2)  # its definition and the timer
        self.assertEqual(APP.count('statusItem?.menu=statusMenu'), 1)  # the setup preview's only
        self.assertNotIn('statusItem?.menu=nil', APP)
        self.assertNotIn('func menuDidClose', APP)
        # Its delegate is what tells the status menu opening (Test my Mac): any menu popped up from here.
        self.assertIn('statusMenu.delegate=self', APP)
        will_open = APP.split('func menuWillOpen(_ menu:NSMenu){')[1].split('\n    }\n')[0]
        self.assertIn('if menu === statusMenu {refreshTestMyMac()}', will_open)

    def test_macos_27_gets_the_flowers_session_and_nothing_else_changes(self):
        sessions = APP.split('func installFlowerSessions(){')[1].split('\n    }\n')[0]
        # Off by the defaults key, before macOS 27, or where the status item does not answer to it.
        self.assertIn('UserDefaults.standard.bool(forKey:bloomPanelSessionsDefaultsKey)', sessions)
        self.assertIn(
            'ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion:27,minorVersion:0,patchVersion:0))',
            sessions,
        )
        self.assertIn(
            'item.responds(to:NSSelectorFromString("setExpandedInterfaceDelegate:"))', sessions
        )
        # The delegate is weak on AppKit's side: the app keeps it.
        self.assertIn('flowerSessions=sessions', sessions)
        self.assertIn('item.setValue(sessions,forKey:"expandedInterfaceDelegate")', sessions)
        self.assertIn('self?.flowerSessionBegan(session)', sessions)
        self.assertIn('self?.flowerSessionEnded(animated:animated)', sessions)
        # It adopts the protocol by name when the system has it, and the log says whether it did.
        self.assertIn('BloomFlowerSessions.adoptProtocol()', sessions)
        self.assertIn('objc_getProtocol("NSStatusItemExpandedInterfaceDelegate")', PANEL)
        self.assertIn('class_addProtocol(BloomFlowerSessions.self, adopted)', PANEL)
        # Read back only if the item answers to the getter (an unknown key would raise).
        self.assertIn(
            'item.responds(to:NSSelectorFromString("expandedInterfaceDelegate")) && (item.value(forKey:"expandedInterfaceDelegate") as AnyObject?) === sessions',
            sessions,
        )
        # The two selectors AppKit documents, and no macOS 27 type: the app builds on any SDK.
        self.assertIn('@objc(statusItem:didBeginExpandedInterfaceSession:)', PANEL)
        self.assertIn('@objc(statusItemDidEndExpandedInterfaceSession:animated:)', PANEL)
        for text in (PANEL, APP):
            code = '\n'.join(l for l in text.splitlines() if not l.strip().startswith('//'))
            for name in (
                'NSStatusItemExpandedInterfaceSession',
                'NSStatusItemExpandedInterfaceDelegate',
            ):
                # Only the protocol's name, as a string handed to the runtime.
                self.assertEqual(code.count(name), code.count('"' + name + '"'))
        # An end just after the session began or just after the app's own focus moved, or with the mouse on
        # the panel, with the panel open, leaves the panel; any other closes it.
        ended = APP.split('func flowerSessionEnded(animated:Bool){')[1].split('\n    }\n')[0]
        self.assertIn('let now=ProcessInfo.processInfo.systemUptime', ended)
        self.assertIn('let since=now-flowerSessionAt', ended)
        self.assertIn(
            'let onPanel=bloomMouseOnPanel(windowFrame:panel?.popoverWindow?.frame,mouse:NSEvent.mouseLocation)',
            ended,
        )
        self.assertIn('let rescuing=panel?.rescuing == true', ended)
        self.assertIn(
            'let end=bloomSessionEnd(shown:shown,rescuing:rescuing,sinceBegan:since,sinceFocusMoved:now-focusMovedAt,mouseOnPanel:onPanel)',
            ended,
        )
        self.assertIn('flowerSession=nil', ended)
        self.assertIn(
            'if end == .close {panel?.close(because:"the system ended the session")}', ended
        )
        # A closed panel ends the session it began: a turn of the run loop later (the system may still be
        # finishing the begin that called this), only if the app still holds that session, and only if it
        # understands the selector.
        end = APP.split('func endFlowerSession(){')[1].split('\n    }\n')[0]
        self.assertIn('guard let session=flowerSession else{return}', end)
        self.assertIn('DispatchQueue.main.async{[weak self] in', end)
        self.assertIn('guard let self=self,self.flowerSession === session else{return}', end)
        self.assertIn('self.flowerSession=nil', end)
        self.assertIn('let cancel=NSSelectorFromString("cancel")', end)
        self.assertIn('if session.responds(to:cancel){_=session.perform(cancel)}', end)
        self.assertIn('made.didClose={[weak self] in self?.endFlowerSession()}', APP)

    def test_the_log_stays_small_and_nothing_watches_the_windows(self):
        # The Oct 16-17 investigation logged who ordered the dashboard, every key change, call stacks and
        # snapshots near each click. That is gone (it is in this PR's commits a1b02de and b706884): the app
        # keeps no observer for it, the dashboard is an ordinary window, and a click's log is a few lines.
        for gone in (
            'BloomDashboardWindow',
            'traceKeyChanges',
            'nearFlowerClick',
            'settledLater',
            'statusWindowsNote',
            'noteStack',
            'callStackSymbols',
            'static func window(',
            'static func rect(',
            'NSWindow.didBecomeKeyNotification',
            'NSWindow.didResignKeyNotification',
        ):
            self.assertNotIn(gone, PANEL + APP)
        self.assertIn(
            'window=NSWindow(contentRect:NSRect(x:0,y:0,width:1280,height:910),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)',
            APP,
        )
        self.assertNotIn('window=dashboard', APP)
        # No line names the app in front, the mouse, a display, a window number or a rectangle.
        for line in [l for l in (PANEL + APP).splitlines() if 'BloomPanelTrace.note(' in l]:
            for word in (
                'frontmostApplication',
                'localizedName',
                'mouseLocation',
                'NSScreen',
                'keyWindow',
                'windowNumber',
                'frame',
            ):
                self.assertNotIn(word, line)
        # The popover asked to close by anything but the app: a session's panel says no and the log says who asked.
        should = PANEL.split('func popoverShouldClose(_ popover: NSPopover) -> Bool {')[1].split(
            '\n    }\n'
        )[0]
        self.assertIn('let bySystem = closeReason == nil', should)
        self.assertIn('let refuse = bySystem && popover.behavior == .applicationDefined', should)
        self.assertIn('return !refuse', should)
        # What the system said when the popover closed itself, if it ever does.
        self.assertIn('info=\\(notification.userInfo.map{String(describing:$0)} ?? "none")', PANEL)
        # A focus move is the app becoming active or the dashboard becoming key; leaving is no move.
        self.assertIn('var focusMovedAt: TimeInterval = -.infinity', APP)
        self.assertIn(
            'func applicationDidBecomeActive(_ notification:Notification){focusMovedAt=ProcessInfo.processInfo.systemUptime}',
            APP,
        )
        self.assertIn(
            'func windowDidBecomeKey(_ notification:Notification){focusMovedAt=ProcessInfo.processInfo.systemUptime}',
            APP,
        )
        self.assertEqual(APP.count('focusMovedAt='), 2)
        self.assertNotIn('applicationDidResignActive', APP)
        self.assertNotIn('windowDidResignKey', APP)

    def test_a_collector_that_stops_takes_the_panel_with_it(self):
        stopped = APP.split('func collectorStopped(_ status:Int32){')[1].split('\n    }\n')[0]
        self.assertIn('panel?.reset()', stopped)
        self.assertEqual(APP.count('BloomMenuBarPanel('), 1)  # made on the first click, kept

    def test_the_earnings_text_is_on_by_default_and_the_status_menu_turns_it_off(self):
        self.assertIn(
            'earningsToggleItem=statusMenu.addItem(withTitle:"Show Earnings on Icon",action:#selector(toggleEarningsOnIcon),keyEquivalent:"")',
            APP,
        )
        self.assertIn(
            'UserDefaults.standard.register(defaults:[menuBarGlanceDefaultsKey:true])', APP
        )
        self.assertIn(
            'UserDefaults.standard.register(defaults:[menuBarEarningsDefaultsKey:true,bloomPanelSessionsDefaultsKey:true])',
            APP,
        )
        toggle = APP.split('@objc func toggleEarningsOnIcon(){')[1].split('\n    }\n')[0]
        self.assertIn('guard !setupPreview else{return}', toggle)
        self.assertIn(
            'UserDefaults.standard.set(!UserDefaults.standard.bool(forKey:menuBarEarningsDefaultsKey),forKey:menuBarEarningsDefaultsKey)',
            toggle,
        )
        self.assertIn('showGlance()', toggle)

    def test_the_text_rides_the_glance_the_icon_already_gets(self):
        # No request or timer of its own: the relay's poll already carries it.
        show = APP.split('func showGlance(){')[1].split('\n    }\n')[0]
        self.assertIn(
            'showEarnings(bloomGlanceEarnings(glance,enabled:earningsOn),label:label,on:button)',
            show,
        )
        earn = APP.split(
            'func showEarnings(_ text:String?,label:String,on button:NSStatusBarButton){'
        )[1].split('\n    }\n')[0]
        self.assertIn(
            'guard shownEarnings != text else{return}', earn
        )  # redrawn only when it changes
        self.assertIn('button.title=text ?? ""', earn)
        self.assertIn('monospacedDigitSystemFont', earn)  # the icon does not shift as digits tick
        self.assertIn('button.imagePosition = text == nil ? .imageOnly : .imageLeft', earn)
        self.assertIn('bloomGlanceEarningsLabel(label,earnings:text)', earn)
        self.assertEqual(
            (NATIVE / 'NotificationRelay.swift').read_text().count('Timer.scheduledTimer'), 1
        )


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class SwiftPolicyTests(unittest.TestCase):
    def run_swift(self, policy, harness, passed):
        # The policy block names CGRect and CGPoint: on a Mac their members come with CoreGraphics (the
        # app has it through AppKit), which Linux does not have and does not need.
        imports = 'import Foundation\n#if canImport(CoreGraphics)\nimport CoreGraphics\n#endif\n'
        exe = compile_swift(imports + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(passed, result.stdout)

    def test_what_the_page_may_say_and_how_tall_the_popover_is(self):
        harness = r"""
func parse(_ text: String) -> Any? { try? JSONSerialization.jsonObject(with: Data(text.utf8)) }
precondition(BloomPanelMessage(parse(#"{"type":"ready"}"#)) == .ready)
precondition(BloomPanelMessage(parse(#"{"type":"open"}"#)) == .open)
precondition(BloomPanelMessage(parse(#"{"type":"menu"}"#)) == .menu)
precondition(BloomPanelMessage(parse(#"{"type":"close"}"#)) == .close)
precondition(BloomPanelMessage(parse(#"{"type":"size","height":412}"#)) == .size(412))
precondition(BloomPanelMessage(parse(#"{"type":"size","height":412.5}"#)) == .size(412.5))
for bad in ["null", "[]", "{}", #""ready""#, #"{"type":"quit"}"#, #"{"type":5}"#, #"{"type":"size"}"#,
            #"{"type":"size","height":0}"#, #"{"type":"size","height":-3}"#, #"{"type":"size","height":"300"}"#,
            #"{"type":"size","height":null}"#] {
    precondition(BloomPanelMessage(parse(bad)) == nil, bad)
}
precondition(BloomPanelMessage(["type": "size", "height": Double.infinity]) == nil)
precondition(BloomPanelMessage(["type": "size", "height": Double.nan]) == nil)
precondition(BloomPanelMessage("ready") == nil && BloomPanelMessage(nil) == nil)
// Within the range, rounded up, and never taller than the screen less the margin.
precondition(bloomPanelHeight(10, screen: nil) == 120)
precondition(bloomPanelHeight(300.2, screen: nil) == 301)
precondition(bloomPanelHeight(5000, screen: nil) == 640)
precondition(bloomPanelHeight(500, screen: 2000) == 500)
precondition(bloomPanelHeight(500, screen: 400) == 376)
precondition(bloomPanelHeight(500, screen: 100) == 120)
precondition(bloomPanelWidth == 340 && bloomPanelFirstHeight == 360 && bloomPanelHeightRange == 120...640)
print("Panel messages passed")
"""
        self.run_swift(block(PANEL, 'menu bar panel policy'), harness, 'Panel messages passed')

    def test_where_the_page_lives_and_what_it_is_told(self):
        harness = r"""
func url(_ text: String) -> URL? { URL(string: text) }
let page = "http://127.0.0.1:8765/menubar.html"
precondition(bloomPanelURL(url("http://127.0.0.1:8765/"))?.absoluteString == page)
precondition(bloomPanelURL(url("http://127.0.0.1:8765/?screen=now#x"))?.absoluteString == page)
precondition(bloomPanelURL(url("http://user:pw@127.0.0.1:8765/"))?.absoluteString == page)
for bad in ["https://127.0.0.1:8765/", "http://localhost:8765/", "http://127.0.0.1/", "http://example.com:8765/", "file:///tmp/x"] {
    precondition(bloomPanelURL(url(bad)) == nil, bad)
}
precondition(bloomPanelURL(nil) == nil)
// Only its own page, on the collector's port, is loaded in the panel or heard from.
let collector = url("http://127.0.0.1:8765/")
precondition(bloomPanelOwnsURL(url(page), collector: collector))
precondition(bloomPanelOwnsURL(url(page + "?x=1"), collector: collector))
for other in ["http://127.0.0.1:8765/", "http://127.0.0.1:8765/menubar.html/x", "http://127.0.0.1:8766/menubar.html",
              "http://localhost:8765/menubar.html", "https://127.0.0.1:8765/menubar.html", "http://127.0.0.1:8765/index.html"] {
    precondition(!bloomPanelOwnsURL(url(other), collector: collector), other)
}
precondition(!bloomPanelOwnsURL(nil, collector: collector) && !bloomPanelOwnsURL(url(page), collector: nil))
precondition(bloomPanelHandlerName == "bloomMenubar" && bloomPanelPath == "/menubar.html")
precondition(bloomPanelVisibleScript(true) == "window.bloomPanel&&window.bloomPanel.visible(true)")
precondition(bloomPanelVisibleScript(false) == "window.bloomPanel&&window.bloomPanel.visible(false)")
print("Panel page passed")
"""
        self.run_swift(block(PANEL, 'menu bar panel policy'), harness, 'Panel page passed')

    def test_what_a_click_on_the_flower_does(self):
        harness = r"""
precondition(bloomFlowerClick(menu: true, available: true, shown: false, sinceClose: 5) == .menu)
precondition(bloomFlowerClick(menu: true, available: true, shown: true, sinceClose: 5) == .menu)
precondition(bloomFlowerClick(menu: true, available: true, shown: false, sinceClose: 0.1) == .menu)
// No collector, no panel: the status menu, as before.
precondition(bloomFlowerClick(menu: false, available: false, shown: false, sinceClose: 5) == .menu)
precondition(bloomFlowerClick(menu: false, available: true, shown: false, sinceClose: 5) == .open)
precondition(bloomFlowerClick(menu: false, available: true, shown: true, sinceClose: 5) == .close)
// The click that closed it (a click outside closes the panel, the flower's included).
precondition(bloomFlowerClick(menu: false, available: true, shown: false, sinceClose: 0.1) == .ignore)
precondition(bloomFlowerClick(menu: false, available: true, shown: false, sinceClose: bloomPanelReopenGap) == .open)
// One click that arrives by two routes (macOS 27) acts once: the second, just after the first, is it.
func same(_ since: TimeInterval) -> Bool { bloomFlowerDuplicate(sinceActed: since, route: .session, actedBy: .session) }
func other(_ since: TimeInterval) -> Bool { bloomFlowerDuplicate(sinceActed: since, route: .action, actedBy: .session) }
precondition(same(0) && same(0.05) && other(0) && other(0.05))
precondition(same(bloomFlowerDuplicateGap - 0.01))
precondition(!same(bloomFlowerDuplicateGap) && !same(30))
precondition(!same(-1) && !other(-1))  // a clock that stepped back is no duplicate
precondition(bloomFlowerDuplicateGap > 0 && bloomFlowerDuplicateGap < 1)
// The other route's half of one click comes when the button is let go: a slow click is still one click.
precondition(other(1.2) && other(bloomFlowerOtherRouteGap - 0.01) && !other(bloomFlowerOtherRouteGap) && !other(30))
precondition(!same(1.2))  // the same route twice, that apart, is two clicks
precondition(bloomFlowerOtherRouteGap > bloomFlowerDuplicateGap && bloomFlowerOtherRouteGap <= 2)
precondition(bloomPanelSessionsDefaultsKey == "BloomPanelSessions")
print("Flower click passed")
"""
        self.run_swift(block(PANEL, 'menu bar panel policy'), harness, 'Flower click passed')

    def test_what_a_click_by_either_route_and_a_session_that_ends_do(self):
        harness = r"""
func step(_ route: BloomFlowerRoute, by acted: BloomFlowerRoute = .session, since: TimeInterval = 30, menu: Bool = false,
          available: Bool = true, shown: Bool = false, close: TimeInterval = 30) -> BloomFlowerStep {
    bloomFlowerStep(route: route, actedBy: acted, sinceActed: since, menu: menu, available: available, shown: shown, sinceClose: close)
}
// A click on its own: open it, close it, or the menu; the click that closed it does nothing.
precondition(step(.session) == .open && step(.action) == .open)
precondition(step(.session, shown: true) == .close && step(.action, shown: true) == .close)
precondition(step(.session, menu: true) == .menu && step(.session, available: false) == .menu)
precondition(step(.session, close: 0.1) == .ignore && step(.action, close: 0.1) == .ignore)
// The second route of one click acts on nothing, whichever acted first, and a slow click is still one.
precondition(step(.action, by: .session, since: 0.2, shown: true) == .duplicate)
precondition(step(.session, by: .action, since: 0.2, shown: true) == .duplicate)
precondition(step(.action, by: .session, since: 1.2, shown: true) == .duplicate)
precondition(step(.action, by: .session, since: 2, shown: true) == .close)  // a later click is a new one
precondition(step(.session, by: .session, since: 1.2, shown: true) == .close)  // the same route, that apart
precondition(step(.session, by: .session, since: 0.2, shown: true) == .duplicate)
precondition(step(.session, by: .session, since: 0.2, menu: true) == .duplicate)  // even a right click, that soon
// Which sessions are still wanted once the click has been dealt with: only the one that holds the panel open.
precondition(bloomSessionWanted(step: .open, shown: true))
precondition(bloomSessionWanted(step: .duplicate, shown: true))
precondition(!bloomSessionWanted(step: .duplicate, shown: false))  // the other route closed it or opened the menu
precondition(!bloomSessionWanted(step: .ignore, shown: false) && !bloomSessionWanted(step: .ignore, shown: true))
precondition(!bloomSessionWanted(step: .close, shown: false) && !bloomSessionWanted(step: .menu, shown: false))
// The system ending the session just after it began, with the panel open, is the focus settling: it stays.
// `moved` is how long ago the app's own focus moved (never, unless a case says so).
func ends(_ shown: Bool, _ since: TimeInterval, moved: TimeInterval = .infinity, mouse: Bool = false, rescuing: Bool = false) -> BloomSessionEnd {
    bloomSessionEnd(shown: shown, rescuing: rescuing, sinceBegan: since, sinceFocusMoved: moved, mouseOnPanel: mouse)
}
precondition(ends(true, 0) == .keep && ends(true, 0.2) == .keep)
// Andrew's Mac, Oct 16 (macOS 27.0.1): the system ended every session 0.51 to 0.66 s after it began.
precondition(ends(true, 0.51) == .keep && ends(true, 0.54) == .keep && ends(true, 0.66) == .keep)
precondition(ends(true, bloomSessionEarlyEndGap - 0.01) == .keep)
precondition(ends(true, bloomSessionEarlyEndGap) == .close)
precondition(ends(true, 30) == .close)
precondition(ends(false, 0.1) == .close)  // nothing to keep
precondition(ends(true, -5) == .close)  // a clock that stepped back keeps nothing
precondition(bloomSessionEarlyEndGap >= 0.8 && bloomSessionEarlyEndGap <= 1.5)
// An end right after the app's own focus moved (the dashboard became key, the app became active) is that move.
precondition(ends(true, 5, moved: 0) == .keep && ends(true, 5, moved: 0.1) == .keep)
precondition(ends(true, 5, moved: bloomFocusSettleGap - 0.01) == .keep)
precondition(ends(true, 5, moved: bloomFocusSettleGap) == .close)
precondition(ends(true, 5, moved: 30) == .close && ends(true, 5, moved: .infinity) == .close)
precondition(ends(true, 5, moved: -1) == .close)  // a clock that stepped back keeps nothing
precondition(ends(false, 5, moved: 0.1) == .close)  // nothing to keep
precondition(bloomFocusSettleGap > 0 && bloomFocusSettleGap <= 1)
// A session that ends while the mouse is on the panel is the user working in it (a click on a control can
// activate the app and move the focus): the panel stays, however late. With no panel there is nothing to keep.
precondition(ends(true, 30, mouse: true) == .keep && ends(true, 0.1, mouse: true) == .keep)
precondition(ends(true, -5, mouse: true) == .keep)
precondition(ends(false, 30, mouse: true) == .close)
// A session that ends while the panel is out for the rescue (closing the popover for it can end the session)
// is not the user leaving, however late: the panel stays, and comes back. With no panel at all, nothing to keep.
precondition(ends(true, 30, rescuing: true) == .keep && ends(true, 1.75, rescuing: true) == .keep)
precondition(ends(true, 30, moved: 30, mouse: false, rescuing: true) == .keep)
precondition(ends(true, -5, rescuing: true) == .keep)
precondition(ends(false, 30, rescuing: true) == .close)
// Where the mouse is: on the panel's window, not past its last point, never with no window.
let win = CGRect(x: 1700, y: 700, width: 360, height: 340)
precondition(bloomMouseOnPanel(windowFrame: win, mouse: CGPoint(x: 1800, y: 900)))
precondition(bloomMouseOnPanel(windowFrame: win, mouse: CGPoint(x: 1700, y: 700)))  // its first point
precondition(!bloomMouseOnPanel(windowFrame: win, mouse: CGPoint(x: 2060, y: 900)))  // past its right edge
precondition(!bloomMouseOnPanel(windowFrame: win, mouse: CGPoint(x: 1800, y: 1040)))  // past its top: the menu bar, the flower
precondition(!bloomMouseOnPanel(windowFrame: win, mouse: CGPoint(x: 100, y: 900)))
precondition(!bloomMouseOnPanel(windowFrame: nil, mouse: CGPoint(x: 1800, y: 900)))
precondition(!bloomMouseOnPanel(windowFrame: .zero, mouse: .zero))
// A click in another app closes the open panel, but not the click that opened it.
precondition(!bloomOutsideClickCloses(sinceShown: 0) && !bloomOutsideClickCloses(sinceShown: 0.1))
precondition(!bloomOutsideClickCloses(sinceShown: bloomOutsideClickGrace - 0.01) && !bloomOutsideClickCloses(sinceShown: -3))
precondition(bloomOutsideClickCloses(sinceShown: bloomOutsideClickGrace) && bloomOutsideClickCloses(sinceShown: 30))
precondition(bloomOutsideClickGrace > 0 && bloomOutsideClickGrace < 1)
// A click in the app's own windows: the dashboard closes the panel, and nothing else does.
func local(_ since: TimeInterval = 5, panel: Bool = false, main: Bool = true) -> Bool {
    bloomLocalClickCloses(sinceShown: since, inPanel: panel, mainCapable: main)
}
precondition(local() && local(bloomOutsideClickGrace) && local(30))
precondition(!local(panel: true) && !local(30, panel: true))  // the panel's own controls
precondition(!local(main: false) && !local(30, main: false))  // the status bar's windows, menus, pop-ups
precondition(!local(0) && !local(bloomOutsideClickGrace - 0.01) && !local(-3))  // the click that opened it
// A reopen request that follows a click on the flower is not the window wanted; a later one is.
precondition(bloomReopenFollowsFlower(sinceFlower: 0) && bloomReopenFollowsFlower(sinceFlower: 0.3))
precondition(!bloomReopenFollowsFlower(sinceFlower: bloomReopenQuietGap) && !bloomReopenFollowsFlower(sinceFlower: 4000))
precondition(!bloomReopenFollowsFlower(sinceFlower: -1))
// A reopen request with no click behind it waits a moment for one, short enough that a Dock click feels at once.
precondition(bloomReopenSettleGap > 0 && bloomReopenSettleGap <= 0.5 && bloomReopenSettleGap < bloomReopenQuietGap)
// The flower clicked: the event's window counts only when it holds the mouse (each display draws its own).
let bar = CGRect(x: 1920, y: 1055, width: 38, height: 25)
precondition(bloomClickLandedIn(windowFrame: bar, mouse: CGPoint(x: 1930, y: 1070)))
precondition(bloomClickLandedIn(windowFrame: bar, mouse: CGPoint(x: 1918.5, y: 1054.5)))  // a point off its edge
precondition(!bloomClickLandedIn(windowFrame: bar, mouse: CGPoint(x: 100, y: 1070)))  // another display's menu bar
precondition(!bloomClickLandedIn(windowFrame: bar, mouse: CGPoint(x: 1930, y: 600)))
precondition(!bloomClickLandedIn(windowFrame: nil, mouse: CGPoint(x: 1930, y: 1070)))
precondition(!bloomClickLandedIn(windowFrame: .zero, mouse: .zero))
print("Flower routes passed")
"""
        self.run_swift(block(PANEL, 'menu bar panel policy'), harness, 'Flower routes passed')

    def test_when_a_panel_that_is_not_on_screen_is_shown_again_and_when_it_is_left_alone(self):
        harness = r"""
// Not on screen after the first show: a first try after a short wait, then longer ones, then none.
precondition(bloomPanelRescueSettle(attempt: 0) == nil && bloomPanelRescueSettle(attempt: -1) == nil)
precondition(bloomPanelRescueSettle(attempt: 1) == 0.2)
precondition(bloomPanelRescueSettle(attempt: 2) == 0.8)
precondition(bloomPanelRescueSettle(attempt: 3) == 2.0)
precondition(bloomPanelRescueSettle(attempt: 4) == nil && bloomPanelRescueSettle(attempt: 100) == nil)
precondition(bloomPanelRescueSettleGaps == [0.2, 0.8, 2.0] && bloomPanelRescueCheckGap == 0.25)
precondition(bloomPanelRescueSettleGaps == bloomPanelRescueSettleGaps.sorted())  // each wait longer than the last
// The whole climb, from the click to the status menu (the first look, the one more, a look after each of the
// tries and the waits between), ends within a few seconds.
precondition(bloomPanelRescueCheckGap * 4 + bloomPanelRescueDoubtGap + bloomPanelRescueSettleGaps.reduce(0, +) < 5.0)
// Seen is drawn, whatever else the window says, and a panel that is drawn is never looked at twice.
func look(_ space: Bool, _ seen: Bool, every: Bool = false, doubted: Bool = false) -> BloomPanelLook {
    bloomPanelLook(onActiveSpace: space, visible: seen, everySpace: every, doubted: doubted)
}
for space in [true, false] {
    for every in [true, false] {
        for doubted in [true, false] { precondition(look(space, true, every: every, doubted: doubted) == .drawn) }
    }
}
// Not seen and not on the active Space: rescued at once. On the active Space and not seen: one more look
// (occlusion is worked out after the window is ordered, and a window can say "here" without being drawn), then rescued.
precondition(look(false, false) == .rescue && look(false, false, doubted: true) == .rescue)
precondition(look(true, false) == .doubt)
precondition(look(true, false, doubted: true) == .rescue)
// After the window was asked to join every Space it is "on" the active one whether or not that Space draws it:
// only being seen counts, and there is no doubt to give.
precondition(look(true, false, every: true) == .rescue && look(true, false, every: true, doubted: true) == .rescue)
precondition(look(false, false, every: true) == .rescue)
precondition(bloomPanelRescueDoubtGap > bloomPanelRescueCheckGap && bloomPanelRescueDoubtGap <= 1)
print("Rescue passed")
"""
        self.run_swift(block(PANEL, 'menu bar panel policy'), harness, 'Rescue passed')

    def test_the_app_reads_todays_earnings_from_every_glance_the_collector_sends(self):
        replies = [reply(1.84), reply(0.061), reply(1234.5), reply(0), reply(None)]
        self.assertEqual(
            [r['today'] for r in replies], ['$1.84', '$0.061', '$1,234.50', '$0.00', None]
        )
        harness = r"""
func parse(_ text: String) -> Any? { try? JSONSerialization.jsonObject(with: Data(text.utf8)) }
let replies = %s
let expected: [String?] = %s
for (reply, want) in zip(replies, expected) {
    let glance = BloomGlance(parse(reply))!
    precondition(glance.today == want, reply)
    precondition(glance.title == "Serving" && glance.icon == "plain")
}
func glance(_ today: Any?) -> BloomGlance { BloomGlance(["icon": "plain", "title": "Serving", "today": today as Any])! }
// Money text and nothing else, never cut short: anything else is no figure (the glance still stands).
for bad in ["", "   ", "1.84", "$", "$-1.84", "$1.84/h", "$$1", "US$1.84", "$ 1.84", "$1e3", "$1,234,567,890,123.45"] {
    precondition(glance(bad).today == nil, bad)
}
precondition(glance(5).today == nil && glance(NSNull()).today == nil && glance(["$1"]).today == nil)
precondition(BloomGlance(["icon": "plain", "title": "Serving"])!.today == nil)
precondition(glance(" $1.84 ").today == "$1.84")
// A new figure is a new glance.
precondition(glance("$1.84") == glance("$1.84") && glance("$1.84") != glance("$1.85"))
// The text beside the flower: today's figure while Show Earnings on Icon is on, else the flower alone.
let earning = glance("$1.84")
precondition(bloomGlanceEarnings(earning, enabled: true) == "$1.84")
precondition(bloomGlanceEarnings(earning, enabled: false) == nil)
precondition(bloomGlanceEarnings(nil, enabled: true) == nil)
precondition(bloomGlanceEarnings(BloomGlance(["icon": "plain", "title": "Serving"]), enabled: true) == nil)
precondition(bloomGlanceEarningsLabel("BloomGauge: Serving", earnings: "$1.84") == "BloomGauge: Serving, today $1.84")
precondition(bloomGlanceEarningsLabel("BloomGauge: Serving", earnings: nil) == nil)
precondition(menuBarEarningsDefaultsKey == "BloomMenuBarEarnings" && menuBarEarningsDefaultsKey != menuBarGlanceDefaultsKey)
// A missed poll keeps the figure for two more, as it keeps the state (the third drops both).
var state = bloomNextGlance(nil, misses: 0, reply: parse(replies[0]))
state = bloomNextGlance(state.glance, misses: state.misses, reply: nil)
precondition(bloomGlanceEarnings(state.glance, enabled: true) == "$1.84")
state = bloomNextGlance(state.glance, misses: state.misses, reply: nil)
state = bloomNextGlance(state.glance, misses: state.misses, reply: nil)
precondition(bloomGlanceEarnings(state.glance, enabled: true) == nil)
print("Earnings text passed")
""" % (
            json.dumps([json.dumps(r, ensure_ascii=False) for r in replies], ensure_ascii=False),
            '['
            + ', '.join('nil' if r['today'] is None else json.dumps(r['today']) for r in replies)
            + ']',
        )
        self.run_swift(block(APP, 'menu bar glance policy'), harness, 'Earnings text passed')


if __name__ == '__main__':
    unittest.main()
