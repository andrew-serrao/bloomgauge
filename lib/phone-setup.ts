// "Set up on your phone" (1.62; Andrew, Oct 16: make remote viewing obvious in setup and keep an
// obvious button until it is set up). Two ways: the private browser link (lib/browser-view.ts,
// read-only, nothing to install) and Tailscale phone access (lib/phone-access.ts, the full app).
// This file is the pure part: the words, what "set up" means, and when the setup step and the
// Overview button show. lib/phone-setup-store.ts keeps the one copy; components/dashboard/
// phone-setup.tsx draws it. Nothing here reaches the network.
import { browserViewCopy } from './browser-view';

export const PHONE_SETUP_KEY = 'bloom-phone-setup-v2';
/** Where "Use Tailscale instead" lands: More › Settings › Phone access (the screen's saved
 * target, read when the dashboard opens after setup). */
export const PHONE_SETTINGS_TARGET = 'settings#phone';

export const phoneSetupText = {
  /** The header button: nothing is on yet. */
  button: 'Set up on your phone',
  /** The header button when Tailscale is already on but the private link is not. */
  linkButton: 'Get a private link',
  /** The setup step. */
  eyebrow: 'RECOMMENDED',
  title: 'Check your Mac from your phone.',
  body: 'Pick one. You can change it later in More.',
  linkTitle: 'Private link',
  linkTag: 'Fastest',
  /** The step's longer line; the sheet's is shorter. */
  linkWhy:
    'Earnings and status in any browser, anywhere. Nothing to install. View only.',
  linkWhyShort:
    'Earnings and status in any browser. Nothing to install. View only.',
  tailscaleTitle: 'Tailscale',
  tailscaleWhy:
    'The full app on your phone, with controls. Needs a free Tailscale account.',
  tailscaleWhyShort: 'Full app with controls. Needs a free Tailscale account.',
  setUpLink: 'Set up the private link',
  tailscaleInstead: 'Use Tailscale instead',
  skip: 'Skip for now',
  stepNote: 'Skipped? A “Set up on your phone” button stays at the top.',
  /** The sheet. */
  sheetTitle: 'On your phone',
  hide: 'Hide this button.',
  hideNote: 'It stays available in More › Settings.',
  /** After the link is made. */
  linkEyebrow: 'PRIVATE LINK',
  linkHeading: 'Open this on your phone.',
  linkHow: 'Scan it, or copy the link and send it to yourself.',
  /** The QR code is not there (a preview, or the helper is missing). */
  linkHowNoQr: 'Copy the link and send it to yourself.',
  linkWarn: `${browserViewCopy.note} Turn it off any time in More › Settings.`,
  done: 'Done',
  working: 'Setting up…',
  failed: 'Could not set up the link. Try again.',
  /** A setup preview turns nothing on: the link shown is an example. */
  previewNote: 'Preview: nothing is turned on. This is an example link.',
} as const;

/** What the Mac says about the two ways. `null`: not read yet (or no answer). */
export type PhoneFacts = {
  /** This build has the private link (GET /api/browser-view `available`). */
  browserAvailable: boolean;
  browserOn: boolean;
  /** Tailscale phone access is enabled (GET /api/remote status 'enabled'). */
  tailscaleOn: boolean;
  /** This is the Mac's own window (the phone cannot set anything up). */
  canManage: boolean;
} | null;

export type PhoneSetupState = { hidden: boolean };
export const freshPhoneSetupState = (): PhoneSetupState => ({ hidden: false });

/** The saved state, or a fresh one for nothing saved or damage. */
export function readPhoneSetupState(raw: string | null): PhoneSetupState {
  try {
    const value: unknown = raw == null ? null : JSON.parse(raw);
    if (
      value &&
      typeof value === 'object' &&
      (value as { hidden?: unknown }).hidden === true
    )
      return { hidden: true };
  } catch {
    /* Damaged: read as new. */
  }
  return freshPhoneSetupState();
}
export const writePhoneSetupState = (state: PhoneSetupState): string =>
  JSON.stringify({ hidden: state.hidden });

/** Either way is on: the step and the button have done their job. */
export const phoneIsSetUp = (facts: PhoneFacts): boolean =>
  !!facts && (facts.browserOn || facts.tailscaleOn);

/** The Mac's window can set up at least one way. */
const phoneCanSetUp = (facts: PhoneFacts): boolean =>
  !!facts && facts.canManage && !phoneIsSetUp(facts);

/**
 * The last step of first-launch setup, right after BloomGauge's own setup finishes: only for a
 * Mac that can set up (not a Mac that only watches another, not the phone), once, and not when
 * a way is already on. A setup preview has no Mac facts: it always shows, so the step can be
 * seen and tested there (it turns nothing on).
 */
export const phoneStepWanted = (facts: PhoneFacts, preview: boolean): boolean =>
  preview || phoneCanSetUp(facts);

/**
 * The small button in the header, in the Mac's window only, unless hidden: "phone" while no way
 * is on; "link" when Tailscale is on but the private link is not (Andrew, Oct 18: a separate
 * button for the link); nothing once the link is on, or when Tailscale is on and this build has
 * no link.
 */
export type PhoneButtonKind = 'phone' | 'link' | null;
export function phoneButtonKind(
  facts: PhoneFacts,
  state: PhoneSetupState,
): PhoneButtonKind {
  if (state.hidden || !facts || !facts.canManage) return null;
  if (!phoneIsSetUp(facts)) return 'phone';
  return facts.tailscaleOn && facts.browserAvailable && !facts.browserOn
    ? 'link'
    : null;
}
export const phoneButtonWanted = (
  facts: PhoneFacts,
  state: PhoneSetupState,
): boolean => phoneButtonKind(facts, state) !== null;

/** Nothing left for the button to offer: the link is on, or Tailscale is on and there is no link. */
export const phoneNothingLeft = (facts: PhoneFacts): boolean =>
  !!facts &&
  (facts.browserOn || (facts.tailscaleOn && !facts.browserAvailable));

/** The facts from the two answers (each `unknown`, from the Mac): null when neither is usable. */
export function readPhoneFacts(browser: unknown, remote: unknown): PhoneFacts {
  const b = browser as Record<string, unknown> | null;
  const r = remote as Record<string, unknown> | null;
  const browserOk =
    !!b &&
    typeof b === 'object' &&
    typeof b.available === 'boolean' &&
    typeof b.on === 'boolean' &&
    typeof b.canManage === 'boolean';
  const remoteOk =
    !!r &&
    typeof r === 'object' &&
    typeof r.status === 'string' &&
    typeof r.canManage === 'boolean';
  if (!browserOk && !remoteOk) return null;
  const bv = browserOk
    ? (b as { available: boolean; on: boolean; canManage: boolean })
    : null;
  const rv = remoteOk ? (r as { status: string; canManage: boolean }) : null;
  return {
    browserAvailable: !!bv?.available,
    browserOn: !!bv?.available && !!bv.on,
    tailscaleOn: rv?.status === 'enabled',
    canManage: !!(bv?.available && bv.canManage) || !!rv?.canManage,
  };
}
