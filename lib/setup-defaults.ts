// The one setup screen's defaults (Andrew, Sep 30: count presses, decisions, approvals and
// waiting, not just clicks). Everything that keeps a Mac earning starts ticked and is turned
// on by the same main button; nothing else is asked during setup. Electricity price, usage
// sharing and phone access stay in More.

import type { LoginItemState } from './setup-bridge';

export const SETUP_PRIVACY_URL = 'https://bloomgauge.io/privacy';
export const setupButtonLabel = 'Agree and open dashboard';
/** The quiet way on when Software Update is the main button (BK Onboarding, Oct 7): the Mac's
 * own macOS major when known. A press first shows setUpAnywayNote and the agree button. */
export const setUpAnyway = (major: number | null | undefined) =>
  major != null && Number.isInteger(major) && major > 0
    ? `Set up on macOS ${major} anyway`
    : 'Set up on this macOS anyway';
/** The one line above the agree button once "Set up on macOS 26 anyway" is pressed. Andrew,
 * Oct 9: say the base reward is gone (Darkbloom enforces macOS 27 for it since Oct 5–8, #1344). */
export const setUpAnywayNote =
  'Gets paid requests for now, but no base reward below macOS 27. Darkbloom may later stop sending it work.';
/** The legal acknowledgement, next to the main button (no separate checkbox); the button
 * says Agree. Short, for a one-screen flow (BK Onboarding's review). It follows the
 * Manager line: the agreed wording while it stays ticked (Andrew, Sep 30). */
export const managerOnDefault =
  'BloomGauge’s Manager runs the model expected to pay most on your Mac, switches when another clearly pays more and, at most once a day, tries an untried model for an hour; you can turn the Manager off any time.';
export const consentFor = (managerOn: boolean) =>
  `Earnings vary; forecasts are estimates, not guaranteed income. ${
    managerOn
      ? managerOnDefault
      : 'BloomGauge won’t switch models until you turn the Manager on.'
  }`;
export const consentText = consentFor(true);
/** After the consent line on the setup screen only: Agree there also agrees to anonymous usage
 * data, which covers feature counts (native/feature_counts.py) and pay summaries
 * (native/pay_sharing.py); the collector records it with setup's complete. One sentence, one
 * Agree (Andrew, Oct 3 11:48: "all of this to be in one agreement"). Details are behind the
 * Privacy notice link next to it (Andrew, Oct 2 23:05). */
export const usageDataLine =
  'BloomGauge also shares anonymous usage data and pseudonymous detailed usage data to improve the app and its estimates.';
/** Next to Software Update when it is the main button. */
export const updateFirstNote =
  'Update to macOS 27 first: Darkbloom’s setup then skips the device-management profile and its password. BloomGauge opens again after the restart, with this screen still here.';
/** The same note with the macOS 27 rule on (lib/macos27.ts NEW_SETUP_REQUIRES_27, passed by
 * the caller): the macOS check above already says why, and macOS 26 can't be set up any more,
 * so no profile line (BK Onboarding, Oct 7). */
export const updateFirstNoteFor = (requires27: boolean) =>
  requires27
    ? 'BloomGauge opens again after the restart, with this screen still here.'
    : updateFirstNote;

/** Andrew (Sep 30): "point users not on macos 27 to update first". Below macOS 26, or on 26
 * before Darkbloom is installed, Software Update is the main button and agreeing becomes
 * "Set up on macOS 26 anyway". A Mac already running Darkbloom on 26 isn't nagged. */
export function updateFirst(
  softwareUpdate: 'required' | 'recommended' | null,
  darkbloomInstalled: boolean,
): boolean {
  return (
    softwareUpdate === 'required' ||
    (softwareUpdate === 'recommended' && !darkbloomInstalled)
  );
}
export const laterNote =
  'Closing the window keeps BloomGauge running in the menu bar. Electricity price, usage sharing and phone access are in More, any time.';

export const keepEarningCopy = {
  heading: 'Keep this Mac earning',
  openAtLogin: {
    title: 'Open BloomGauge at login',
    detail:
      'So it keeps watching and restarting Darkbloom after your Mac restarts.',
  },
  // Andrew (Sep 30): Manager on is a ticked line for new installs.
  manager: {
    title: 'Let the Manager run the recommended model (Manager on)',
    // Removing the home model (Oct 29): a new install's Manager runs Recommended, which moves
    // only after another model has led for 15 minutes, at most twice an hour. Trials (#203,
    // native/explore.py): on by default, so setup names them.
    detail:
      'It runs the model expected to pay most here, switches only when another clearly pays more, and recovers by itself. At most once a day it may try a model with no real pay yet for an hour. Turn the Manager off any time.',
  },
  keepLoaded: {
    title: 'Keep my model loaded',
    detail:
      'Darkbloom pays the base reward only while a model is loaded. BloomGauge uses Darkbloom’s own setting.',
  },
  notifications:
    'macOS asks once to allow notifications, so BloomGauge can tell you when this Mac needs you.',
} as const;

/** Keep my model loaded's line. With the base-reward notice on (lib/macos27.ts
 * BASE_REWARD_NOTICE_27, passed by the caller), it says the base reward needs macOS 27. */
export const keepLoadedDetailFor = (baseNeeds27: boolean) =>
  baseNeeds27
    ? 'Darkbloom pays the base reward only while a model is loaded, on macOS 27 or later. BloomGauge uses Darkbloom’s own setting.'
    : keepEarningCopy.keepLoaded.detail;

/** Darkbloom's own site, linked inside setup's fallback line (BK Onboarding, Oct 7). */
export const DARKBLOOM_SITE = {
  href: 'https://darkbloom.dev',
  label: 'darkbloom.dev',
  inline: true,
} as const;

/** Setup's Darkbloom check. Before sign-in it is one row, not two pending dots for one
 * missing step: the "Confirmed earnings" row appears once there is a login to check. */
export function darkbloomCheck({
  installed,
  online,
  loginPresent,
  earningsConnected,
  inApp = false,
  canEarn = true,
  afterUpdate = false,
}: {
  installed: boolean;
  online: boolean;
  loginPresent: boolean;
  earningsConnected: boolean;
  /** BloomGauge sets Darkbloom up itself after "Agree and set up" (no Terminal). */
  inApp?: boolean;
  /** This Mac passes Darkbloom's checks (chip, memory, macOS). */
  canEarn?: boolean;
  /** Software Update comes first (below macOS 27): BloomGauge's own setup follows it. */
  afterUpdate?: boolean;
}): {
  good: boolean;
  detail: string;
  showEarnings: boolean;
  /** A link inside `detail`: its label is a word of the sentence (CheckRow links it there). */
  link?: { href: string; label: string; inline: true };
} {
  const showEarnings = loginPresent || earningsConnected;
  // No Terminal (Andrew, Oct 1): never "a command to paste" (BK Onboarding, Oct 7).
  const fallback = !inApp && !afterUpdate;
  const rest = inApp
    ? 'BloomGauge sets it up for you, as listed below.'
    : afterUpdate
      ? 'BloomGauge sets it up for you after the macOS update.'
      : `If BloomGauge can’t set it up here, install Darkbloom from ${DARKBLOOM_SITE.label}, then reopen BloomGauge.`;
  const notInstalled = !installed && canEarn;
  return {
    good: installed && showEarnings,
    showEarnings,
    ...(notInstalled && fallback ? { link: DARKBLOOM_SITE } : {}),
    detail: !installed
      ? canEarn
        ? `Not installed yet. ${rest}`
        : viewerOnly
      : !showEarnings
        ? `Installed, not signed in yet. ${
            inApp ? rest : 'Press Sign in to Darkbloom on the dashboard.'
          }`
        : online
          ? 'Installed and running.'
          : 'Installed. The dashboard shows how to start a model.',
  };
}

/** A Mac Darkbloom won't accept (BK Onboarding, Sep 30): no setup to invite. */
export const viewerOnly =
  'This Mac can’t earn with Darkbloom yet. BloomGauge still shows earnings from your other Macs.';

export type KeepLoadedOffer = {
  /** This build has the setting and Darkbloom can use it on this Mac. */
  available: boolean;
  /** Already on (nothing to send). */
  on: boolean;
};

/** Keep my model loaded, from GET /api/optimizer/control's `keepLoaded` part. Only builds
 * with Guardian have it (guardian_idle.py); this reads just what setup needs, so shared code
 * never imports the private lib/guardian-* modules. */
export function keepLoadedOffer(control: unknown): KeepLoadedOffer | null {
  const record = (v: unknown): v is Record<string, unknown> =>
    !!v && typeof v === 'object' && !Array.isArray(v);
  const view = record(control) ? control.keepLoaded : null;
  if (
    !record(view) ||
    typeof view.enabled !== 'boolean' ||
    typeof view.state !== 'string' ||
    view.state === 'unsupported'
  )
    return null;
  return { available: true, on: view.enabled };
}

export type FinishPlan = {
  /** The app's `finish` command, or null outside the app. */
  native: { openAtLogin: boolean; notifications: boolean } | null;
  /** Turn on Keep my model loaded through guardian_idle's own on-path. */
  keepLoaded: boolean;
};

/** What the main button turns on, from the ticks the person left. */
export function finishPlan({
  app,
  loginState,
  openAtLogin,
  keepLoaded,
  keepLoadedTicked,
}: {
  app: boolean;
  loginState: LoginItemState | null;
  openAtLogin: boolean;
  keepLoaded: KeepLoadedOffer | null;
  keepLoadedTicked: boolean;
}): FinishPlan {
  return {
    native:
      app && loginState !== 'preview'
        ? {
            openAtLogin: openAtLogin && loginState !== 'on',
            notifications: true,
          }
        : null,
    keepLoaded: !!keepLoaded?.available && !keepLoaded.on && keepLoadedTicked,
  };
}
