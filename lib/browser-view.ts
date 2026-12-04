// View from any browser (b57-browser-view; BK Main, Thu Oct 8; in user builds since 1.62): a
// private, read-only page with this Mac's earnings and status at https://bloomgauge.io/v/<token>,
// for a computer that can't run Tailscale. The Mac sends it (native/browser_view.py); this file
// is the Settings row's words and the reading of GET /api/browser-view. No imports, so node's
// test runner loads it.

/** In user builds since 1.62 (Andrew, Oct 16: "yes ship in 1.62"; wording and privacy line OK'd
 * from the mock). Off by default for each person: nothing leaves the Mac until they turn it on.
 * Setting this false hides the row, the setup step and the phone button. Native mirror:
 * native/browser_view.py BROWSER_VIEW (lib/browser-view.test.mjs checks they agree), which also
 * has PERSONAL_ONLY (False since 1.62): the way to keep it to personal builds again. */
export const BROWSER_VIEW = true as boolean;

/** The page's host (native/browser_view.py PAGE_BASE); the API is on bloomformac.com. */
export const PAGE_BASE = 'https://bloomgauge.io';
export const BROWSER_VIEW_PATH = '/api/browser-view';
export const BROWSER_VIEW_ACTION = 'browser-view';
/** The private link as a QR code (Mac only, while on). */
export const BROWSER_VIEW_QR_PATH = '/api/browser-view/qr.png';

export const browserViewCopy = {
  title: 'View from any browser',
  /** Under the switch while it is off. */
  off: 'Check earnings and status from any browser with a private link.',
  /** Under the link while it is on (BK Main's words, Oct 8). */
  note: 'Anyone with this link can see this Mac’s earnings and status. No controls.',
  linkLabel: 'Your private link',
  copy: 'Copy',
  copied: 'Copied',
  newLink: 'New link',
  /** The phone shows the state only. */
  macOnly: 'Turn this on or off in BloomGauge on your Mac.',
  notSaved: 'Could not save. Try again.',
  /** The site refused the snapshot (400, 413, 415). */
  refused: 'The website refused the last update.',
  selected: 'The link is selected. Copy it from the box.',
} as const;

/** 'failed': no answer, or one to try again later; 'refused': the site won't take the
 * snapshot (400, 413, 415: native/browser_view.py REFUSED). */
export type BrowserViewSending = 'ok' | 'waiting' | 'failed' | 'refused';

export type BrowserView = {
  /** This build has it (native/browser_view.py available()). */
  available: boolean;
  on: boolean;
  /** The Mac's window; false on the phone. */
  canManage: boolean;
  /** The private link, on the Mac only while on. */
  link: string | null;
  lastSentAt: number | null;
  sending: BrowserViewSending | null;
};

const LINK = /^https:\/\/bloomgauge\.io\/v\/[A-Za-z0-9_-]{43}$/;
const SENDING: readonly BrowserViewSending[] = [
  'ok',
  'waiting',
  'failed',
  'refused',
];

/** GET /api/browser-view's answer, or null when it isn't one. A link must be the page's own
 * address with a 43-character token; anything else is dropped rather than shown. */
export function readBrowserView(value: unknown): BrowserView | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.available !== 'boolean' ||
    typeof v.on !== 'boolean' ||
    typeof v.canManage !== 'boolean'
  )
    return null;
  const sending = SENDING.includes(v.sending as BrowserViewSending)
    ? (v.sending as BrowserViewSending)
    : null;
  const at =
    typeof v.lastSentAt === 'number' && Number.isFinite(v.lastSentAt)
      ? v.lastSentAt
      : null;
  const on = v.available && v.on;
  return {
    available: v.available,
    on,
    canManage: v.available && v.canManage,
    link: on && typeof v.link === 'string' && LINK.test(v.link) ? v.link : null,
    lastSentAt: on ? at : null,
    sending: on ? sending : null,
  };
}

/** The row shows: the build has it (both switches) and the Mac said so. */
export const browserViewShown = (view: BrowserView | null) =>
  BROWSER_VIEW && !!view?.available;

/** One short line about the last update while on: "Updated just now", "Updated 3 min ago",
 * "Sending the first update…", "Can't reach the website. Trying again every 2 minutes.",
 * "The website refused the last update." */
export function browserViewStatus(
  view: BrowserView,
  now = Date.now() / 1000,
): string | null {
  if (!view.on) return null;
  if (view.sending === 'refused') return browserViewCopy.refused;
  if (view.sending === 'failed')
    return 'Can’t reach the website. Trying again every 2 minutes.';
  if (view.lastSentAt == null) return 'Sending the first update…';
  const minutes = Math.max(0, Math.floor((now - view.lastSentAt) / 60));
  if (minutes < 1) return 'Updated just now';
  if (minutes < 60) return `Updated ${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return `Updated ${hours} h ago`;
}
