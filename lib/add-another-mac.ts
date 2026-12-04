// Add another Mac, phase A (Andrew, Oct 1 2026): get BloomGauge onto the person's other Macs.
// An "Add another Mac" button on My Macs and in More, and a one-time card on Overview, open a
// sheet with one static link to the website's download section: Copy link, Share… (the macOS
// share sheet through App.swift's bloomShare handler, or the phone's own in a browser) and, in
// BloomGauge on the Mac, a QR code drawn on the Mac (GET /api/add-another-mac/qr.png). The link
// has no IDs and no account or device details, and nothing here sends anything anywhere.
//
// The card follows the star card's rules (lib/star-prompt.ts) and waits behind the star card
// in the line of one-time cards: the Mac keeps the
// choice and says when it has to wait (GET/POST /api/add-another-mac, native/add_another_mac.py
// and native/one_time_cards.py). This browser keeps a copy only as a fallback for a save that
// didn't reach the Mac.

/** The website's download section ("Download BloomGauge"). Static: no query, no IDs. */
export const addAnotherMacLink = 'https://bloomgauge.io/#release';
/** The QR code for that link, drawn by BloomGauge on the Mac. */
export const addAnotherMacQr = '/api/add-another-mac/qr.png';
export const addMacCardLocalKey = 'bloom-add-another-mac-v1';
/** The card waits until this Mac has earned on this many separate days (native/star_prompt.py
 * earning_days, the rule the star card used before it moved to seven days of use). */
export const ADD_MAC_EARNING_DAYS = 3;

export const addAnotherMacText = {
  button: 'Add another Mac',
  moreDetail: 'Send the download link to your other Mac.',
  /** All Macs' row button (1.62 polish; the Tailscale steps fold under Connect a Mac). */
  rowAction: 'Send link',
  cardTitle: 'Have another Mac?',
  cardBody: 'BloomGauge can set up Darkbloom on it too.',
  notNow: 'Not now',
  sheetTitle: 'Add another Mac',
  sheetBody:
    'On your other Mac, open this link and download BloomGauge. It checks the Mac and sets up Darkbloom for you, no Terminal needed.',
  requirements:
    'Needs an Apple Silicon Mac with 48 GB+ memory. Update to macOS 27 first.',
  linkLabel: 'Download link',
  copy: 'Copy link',
  copied: 'Copied',
  copyFailed: 'The link is selected. Copy it from the box above.',
  share: 'Share…',
  shareFailed: 'Sharing didn’t open. Use Copy link instead.',
  qrAlt: 'QR code for the BloomGauge download link',
  qrCaption: 'Scan with your iPhone, then open it on the Mac.',
} as const;

export type AddMacCardAction = 'add' | 'dismiss';
export type AddMacCardStatus = {
  schema: 1;
  available: boolean;
  setupComplete: boolean;
  /** Separate days this Mac earned since setup, capped at ADD_MAC_EARNING_DAYS. */
  earningDays: number;
  /** A one-time card ahead of it in line (the GitHub star card) is still open, or was closed
   * today. */
  waiting: boolean;
  closed: boolean;
};

export function validAddMacCardStatus(v: unknown): v is AddMacCardStatus {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (
    r.schema === 1 &&
    typeof r.available === 'boolean' &&
    typeof r.setupComplete === 'boolean' &&
    typeof r.waiting === 'boolean' &&
    typeof r.closed === 'boolean' &&
    Number.isInteger(r.earningDays) &&
    (r.earningDays as number) >= 0 &&
    (r.earningDays as number) <= ADD_MAC_EARNING_DAYS
  );
}

/**
 * The star card's rules, plus its place in line: show the card only when the Mac can keep the
 * choice, setup is finished, this Mac has earned on 3 separate days, nobody closed it (here or
 * on another device), it isn't waiting its turn, the live readings say it is earning right
 * now, and no problem or setup card is on screen.
 */
export function shouldShowAddMacCard({
  status,
  closedHere,
  earning,
  otherCards,
  problemPrompt,
}: {
  /** null while loading, or when the Mac can't be reached or read. */
  status: AddMacCardStatus | null;
  /** Answered in this browser, even if the Mac didn't get it yet. */
  closedHere: boolean;
  /** Fresh live readings: provider online, earnings confirmed and recent. */
  earning: boolean;
  /** Problem and setup cards on Overview right now (lib/overview-cards). */
  otherCards: number;
  /** The "report a problem" prompt is up. */
  problemPrompt: boolean;
}): boolean {
  return (
    !closedHere &&
    status !== null &&
    status.available &&
    status.setupComplete &&
    !status.closed &&
    !status.waiting &&
    status.earningDays >= ADD_MAC_EARNING_DAYS &&
    earning &&
    otherCards === 0 &&
    !problemPrompt
  );
}

export type LocalAddMacChoice = { action: AddMacCardAction; saved: boolean };

/** This browser's copy of the choice; `saved` once the Mac confirmed it. */
export function readLocalAddMacChoice(
  raw: string | null,
): LocalAddMacChoice | null {
  try {
    const value: unknown = JSON.parse(raw || 'null');
    if (!value || typeof value !== 'object' || Array.isArray(value))
      return null;
    const { action, saved } = value as Record<string, unknown>;
    return (action === 'add' || action === 'dismiss') &&
      typeof saved === 'boolean'
      ? { action, saved }
      : null;
  } catch {
    return null;
  }
}

export const writeLocalAddMacChoice = (choice: LocalAddMacChoice) =>
  JSON.stringify({ action: choice.action, saved: choice.saved });

type ShareHandler = { postMessage: (message: unknown) => void };
type Scope = {
  webkit?: { messageHandlers?: { bloomShare?: ShareHandler } };
  navigator?: {
    share?: (data: { url: string }) => Promise<void>;
    clipboard?: { writeText: (text: string) => Promise<void> };
  };
};

/** App.swift's bloomShare handler, or null outside BloomGauge on the Mac (the phone, a browser). */
export function shareBridge(scope: unknown = globalThis): ShareHandler | null {
  const handler = (scope as Scope | undefined)?.webkit?.messageHandlers
    ?.bloomShare;
  return handler && typeof handler.postMessage === 'function' ? handler : null;
}

/** How Share… works here: the Mac's share sheet, the browser's own (the phone), or not at all. */
export function shareWay(
  scope: unknown = globalThis,
): 'mac' | 'browser' | null {
  if (shareBridge(scope)) return 'mac';
  return typeof (scope as Scope | undefined)?.navigator?.share === 'function'
    ? 'browser'
    : null;
}

export type ButtonRect = {
  left: number;
  top: number;
  width: number;
  height: number;
};

/** All the Mac app hears from Share…: where the button is, so its share sheet opens beside it.
 * The app shares its own copy of the link, never one from the page. */
export function shareCommand(rect: ButtonRect) {
  const at = (n: number) =>
    Number.isFinite(n) ? Math.round(Math.max(-1e5, Math.min(1e5, n))) : 0;
  return {
    action: 'add-another-mac',
    x: at(rect.left),
    y: at(rect.top),
    width: Math.max(0, at(rect.width)),
    height: Math.max(0, at(rect.height)),
  };
}

/** Share…: the Mac's share sheet beside the button, else the browser's (the phone). False only
 * when no share sheet could open; closing one without sharing is fine. */
export async function shareAddAnotherMacLink(
  rect: ButtonRect,
  scope: unknown = globalThis,
): Promise<boolean> {
  const bridge = shareBridge(scope);
  if (bridge) {
    try {
      bridge.postMessage(shareCommand(rect));
      return true;
    } catch {
      return false;
    }
  }
  const share = (scope as Scope | undefined)?.navigator?.share;
  if (typeof share !== 'function') return false;
  try {
    await share.call((scope as Scope).navigator, { url: addAnotherMacLink });
    return true;
  } catch (error) {
    return (error as { name?: unknown } | null)?.name === 'AbortError';
  }
}

/** Copy link: true once the link is on the clipboard. */
export async function copyAddAnotherMacLink(
  scope: unknown = globalThis,
): Promise<boolean> {
  const clipboard = (scope as Scope | undefined)?.navigator?.clipboard;
  try {
    if (!clipboard) return false;
    await clipboard.writeText(addAnotherMacLink);
    return true;
  } catch {
    return false;
  }
}
