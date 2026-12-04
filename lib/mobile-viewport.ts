/** Keep the phone app frame in the visible viewport, including keyboard/resume.
 * The footer is a grid row, so it never relies on a fixed bottom offset.
 *
 * The readings go on <html>, not the frame, so the dialogs (portaled to <body>, outside the
 * frame) size and centre themselves on the same visible area (globals.css --dialog-safe-*).
 */

/** What one update reads from the window, in CSS pixels. */
export type ViewportReading = {
  /** visualViewport.height (or innerHeight without one). */
  height: number;
  innerHeight: number;
  innerWidth: number;
  /** screen.width / screen.height: iOS reports the portrait size in either orientation. */
  screenWidth: number;
  screenHeight: number;
  /** env(safe-area-inset-top), measured. */
  safeTop: number;
  /** An iPhone/iPad Home Screen web app (standalone display). */
  standalone: boolean;
};

/**
 * The part of the screen the viewport leaves out at the bottom of an iPhone Home Screen web
 * app, in CSS pixels (0 when nothing is missing).
 *
 * Andrew's iPhone, Oct 7 (393×852 points, standalone, black-translucent status bar,
 * viewport-fit=cover): WebKit sized the layout viewport (innerHeight, visualViewport.height,
 * 100vh/100dvh) to the screen less the 59 px status bar while still drawing the page from the
 * screen's top edge. Everything sized to the viewport (the frame, so the tab bar; the dialogs)
 * ended 59 px (about a centimetre) above the bottom, over an empty dark strip.
 *
 * WebKit also paints nothing of the page below that short viewport (Oct 7, 18:52: beta 56 sized
 * the frame 59 px taller to reach the edge, and the tab bar's labels were cut off there). So
 * the frame stays the viewport's height; the strip is --app-viewport-extra, and the tab bar
 * drops the bottom safe-area padding that strip already covers (the home indicator sits in it).
 *
 * Only that exact case counts: a standalone app whose viewport is short of the screen by the
 * status bar's own inset, with no keyboard up and no pinch zoom (visualViewport.height equals
 * innerHeight). Safari tabs, a correct viewport (innerHeight is the screen), an iPad window
 * smaller than the screen and an open keyboard all read 0.
 */
export function standaloneShortfall(r: ViewportReading): number {
  const values = [
    r.height,
    r.innerHeight,
    r.innerWidth,
    r.screenWidth,
    r.screenHeight,
    r.safeTop,
  ];
  if (!r.standalone || !values.every(Number.isFinite) || !(r.safeTop > 0)) return 0;
  // The keyboard (or a zoom) shrinks the visual viewport: keep reading it as it is.
  if (Math.abs(r.height - r.innerHeight) > 1) return 0;
  const landscape = r.innerWidth > r.innerHeight;
  const screenHeight = landscape
    ? Math.min(r.screenWidth, r.screenHeight)
    : Math.max(r.screenWidth, r.screenHeight);
  const missing = screenHeight - r.innerHeight;
  return missing > 0 && Math.abs(missing - r.safeTop) <= 2 ? missing : 0;
}

/** An iPhone/iPad Home Screen web app: navigator.standalone is Safari's own flag; the
 * display-mode query is the standard one, trusted only on an Apple touch device. */
export function appleStandalone(): boolean {
  if (typeof window === 'undefined') return false;
  const nav = navigator as Navigator & { standalone?: boolean };
  if (nav.standalone === true) return true;
  const ua = nav.userAgent || '';
  const appleTouch =
    /iPhone|iPad|iPod/.test(ua) ||
    (/Macintosh/.test(ua) && (nav.maxTouchPoints ?? 0) > 1);
  return (
    appleTouch &&
    !!window.matchMedia?.('(display-mode: standalone)').matches
  );
}

export function bindMobileViewport(frame: HTMLElement) {
  const root = document.documentElement;
  const viewport = window.visualViewport;
  // env(safe-area-inset-top) as a number: a hidden probe's padding.
  const probe = document.createElement('div');
  probe.setAttribute('aria-hidden', 'true');
  probe.style.cssText =
    'position:fixed;top:0;left:0;width:0;height:0;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-top,0px)';
  document.body.appendChild(probe);
  let pending = 0;
  let settleTimer: ReturnType<typeof setTimeout> | undefined;
  const clear = () => {
    for (const name of [
      '--app-viewport-height',
      '--app-viewport-top',
      '--app-viewport-extra',
    ]) {
      root.style.removeProperty(name);
      // Older builds set these on the frame itself.
      frame.style.removeProperty(name);
    }
  };
  const update = () => {
    pending = 0;
    // Let the browser own pinch zoom; do not resize the app under magnification.
    const normalScale = !viewport || Math.abs(viewport.scale - 1) < 0.01;
    const height = viewport?.height ?? window.innerHeight;
    const top = viewport?.offsetTop ?? 0;
    if (
      normalScale &&
      Number.isFinite(height) &&
      height > 0 &&
      Number.isFinite(top)
    ) {
      const extra = standaloneShortfall({
        height,
        innerHeight: window.innerHeight,
        innerWidth: window.innerWidth,
        screenWidth: window.screen?.width ?? NaN,
        screenHeight: window.screen?.height ?? NaN,
        safeTop: parseFloat(getComputedStyle(probe).paddingTop) || 0,
        standalone: appleStandalone(),
      });
      // The frame is exactly the viewport: WebKit doesn't paint below it (standaloneShortfall).
      root.style.setProperty('--app-viewport-height', `${height}px`);
      root.style.setProperty('--app-viewport-top', `${Math.max(0, top)}px`);
      // The unpainted strip under the viewport, which holds the home indicator: the tab bar and
      // the bottom-anchored strips (an ⓘ, the report prompt) leave out that much safe area.
      root.style.setProperty('--app-viewport-extra', `${extra}px`);
    } else {
      clear();
    }
  };
  const schedule = () => {
    if (!pending) pending = requestAnimationFrame(update);
  };
  const settle = () => {
    schedule();
    clearTimeout(settleTimer);
    // WebKit can dispatch resize/focus before its final viewport values land.
    settleTimer = setTimeout(schedule, 300);
  };
  root.classList.add('bloom-mobile-view');
  update();
  viewport?.addEventListener('resize', settle);
  viewport?.addEventListener('scroll', schedule);
  window.addEventListener('resize', settle);
  window.addEventListener('orientationchange', settle);
  window.addEventListener('pageshow', settle);
  document.addEventListener('visibilitychange', settle);
  document.addEventListener('focusin', settle);
  document.addEventListener('focusout', settle);
  return () => {
    cancelAnimationFrame(pending);
    clearTimeout(settleTimer);
    viewport?.removeEventListener('resize', settle);
    viewport?.removeEventListener('scroll', schedule);
    window.removeEventListener('resize', settle);
    window.removeEventListener('orientationchange', settle);
    window.removeEventListener('pageshow', settle);
    document.removeEventListener('visibilitychange', settle);
    document.removeEventListener('focusin', settle);
    document.removeEventListener('focusout', settle);
    root.classList.remove('bloom-mobile-view');
    probe.remove();
    clear();
  };
}
