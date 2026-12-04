// Setup as separate flows (Andrew, Oct 5: one for existing Darkbloom users, one for new
// users, both simple and straightforward; work/onboarding-2026-09-30/SPEC-TWO-FLOWS.md).
// Detection decides the flow, never the download link. Rules for every flow: nothing touches
// Darkbloom before a press; one short screen; requirement rows only when something is wrong;
// one agreement line; Overview first after setup.

import type { AppLocation } from './update-status';

// lib/setup-requirements MIN_MEMORY_GB (a type-only import above: node's test loader resolves
// no extensionless relative import; setup-flow.test.mjs checks they agree).
const MIN_MEMORY_GB = 48;

/** Which screen first launch shows. 'chooser': no Darkbloom on a Mac that can earn, so the
 * person picks between 'new' (BloomGauge sets Darkbloom up) and 'viewer'. */
export type SetupFlow = 'existing' | 'chooser' | 'new' | 'viewer';

/** Flow A's keep-earning lines (Manager, Keep my model loaded) for an existing provider:
 * unticked, watch only (pending Andrew's answer; the spec's recommended default). One flip
 * here changes both. New providers keep them ticked, as today. */
export const EXISTING_PROVIDER_KEEP_EARNING_TICKED = false;

/** The routing table (spec, "How the app picks the flow"). `darkbloomInstalled` is
 * GET /api/setup's providerInstalled (Darkbloom's command is on this Mac, verified or not);
 * `canEarn` is the requirement checks (Apple Silicon, 48 GB+, macOS 26+). With the macOS 27
 * rule on (lib/macos27.ts NEW_SETUP_REQUIRES_27), a Mac that needs only a macOS update still
 * gets the chooser: "Watch my other Macs" stays, and flow B sends it to Software Update first. */
export function setupFlow({
  darkbloomInstalled,
  canEarn,
}: {
  darkbloomInstalled: boolean;
  canEarn: boolean;
}): Exclude<SetupFlow, 'new'> {
  if (darkbloomInstalled) return 'existing';
  return canEarn ? 'chooser' : 'viewer';
}

/** The main button's count for a flow (lib/setup-counts mainButton's inputs). 'viewer' is
 * today's viewer path: a Continue press. */
export function flowCountInputs(
  flow: SetupFlow,
  {
    inApp,
    canEarn,
    primaryUpdate,
  }: { inApp: boolean; canEarn: boolean; primaryUpdate: boolean },
) {
  return flow === 'viewer'
    ? { inApp: false, canEarn: false, primaryUpdate }
    : flow === 'existing'
      ? { inApp: false, canEarn, primaryUpdate }
      : { inApp, canEarn, primaryUpdate };
}

/** What the one press does for an existing provider: completes BloomGauge's own setup and
 * nothing in Darkbloom (no in-app setup, Manager and Keep my model loaded as ticked, off by
 * default). The no-change guarantee, in one place. */
export function existingProviderPress({
  managerTicked,
  keepLoadedTicked,
}: {
  managerTicked: boolean;
  keepLoadedTicked: boolean;
}) {
  return {
    agreeToSetup: false as const,
    manager: managerTicked,
    keepLoaded: keepLoadedTicked,
  };
}

// -- Flow A: existing provider ------------------------------------------------------------

export const existingTitle = 'Darkbloom is on this Mac';
export const existingButton = 'Open dashboard';
/** The options summary, with Change after it (unticked default). */
export const existingOptionsLine =
  'BloomGauge watches only. Turn on the Manager any time in Control, Now.';
/** What an existing Darkbloom account's history looks like to BloomGauge (lib/history-start.ts:
 * Darkbloom's account-earnings API returns the latest 1,000 earnings and no way to ask for older). */
export const existingHistoryLine =
  'BloomGauge reads your lifetime total and your latest 1,000 earnings from Darkbloom, about 3 hours on a busy Mac. Older history is not available. From now on it records everything on this Mac.';
/** The same line once a keep-earning option is ticked under Change. */
export const existingOptionsLineOn = 'BloomGauge keeps this Mac earning.';
export const signInLabel = 'Sign in to Darkbloom';

/** Flow A's one live status line (BK Onboarding's strings). `unverified`: an installed
 * Darkbloom BloomGauge can't verify (today's 'leave-alone'); it only watches that one. */
export function existingStatusLine({
  online,
  model,
  loginPresent,
  unverified,
}: {
  online: boolean;
  model: string;
  loginPresent: boolean;
  unverified: boolean;
}): { text: string; signIn: boolean } {
  if (unverified)
    return {
      text: 'BloomGauge will only watch this Darkbloom.',
      signIn: false,
    };
  if (!loginPresent) return { text: 'Not signed in.', signIn: true };
  if (online)
    return {
      text: model ? `Running ${model}.` : 'Running.',
      signIn: false,
    };
  return {
    text: 'Stopped. You can start it from the dashboard.',
    signIn: false,
  };
}

// -- Chooser ------------------------------------------------------------------------------

export const chooserTitle = 'Welcome to BloomGauge';
export const chooserNew = {
  title: 'Set up this Mac to earn',
  detail:
    'Installs Darkbloom for you. New or existing account. About 5 minutes of your time, no Terminal. Earning starts once the model has downloaded.',
} as const;
export const chooserViewer = {
  title: 'Watch my other Macs',
  detail: 'This Mac won’t earn. See your other Mac’s earnings here.',
} as const;

// -- Flow B: new provider -----------------------------------------------------------------
// Today's setup screen, unchanged (Andrew, Oct 5: "fewer words is for the app itself, not the
// onboarding flow"); its words live in lib/setup-defaults, lib/darkbloom-consent and
// first-launch.tsx. Only its Back link (from the chooser) is new.

export const backLabel = 'Back';
/** Next to today's explanation: what Macs like this one earn (bloomgauge.io/earnings). */
export const earningsLink = {
  label: 'What Macs like this earn',
  href: 'https://bloomgauge.io/earnings',
} as const;

// -- Flow C: viewer -----------------------------------------------------------------------

export const viewerTitle = 'Watch your earning Mac from here';
export const viewerBody =
  'On the Mac that earns, open BloomGauge → More → Settings → Phone access and copy its address. Paste it here.';
export const viewerIneligible = `This Mac can’t earn with Darkbloom (it needs Apple Silicon and ${MIN_MEMORY_GB} GB+).`;
export const viewerFields = {
  address: 'Paste the private HTTPS address',
  name: 'Studio Mac',
} as const;
/** After Connect (AJ: "input the tailnet link and have the exact same functionality"): the
 * earning Mac's own dashboard fills this window, remembered as home, under a small
 * "Watching {name} · Change" bar (App.swift startWatching). It is also added to My Macs. */
export const viewerConnect = 'Connect';
export const viewerSkip = 'Skip for now';
export const viewerHelp = {
  lead: 'Needs Tailscale on both Macs.',
  label: 'How to set it up',
  href: 'https://bloomgauge.io/guide',
} as const;
/** A name for the other Mac when the optional field is left empty. */
export const viewerDefaultName = 'Earning Mac';

// -- The agreement line (the same in every flow) ------------------------------------------

export const agreement = {
  lead: 'By continuing you agree to the',
  terms: 'terms',
  /** Left out of a test build (it shares nothing). */
  usage:
    'BloomGauge shares anonymous and pseudonymous usage data to improve the app and its estimates.',
  privacy: 'Privacy notice',
} as const;
export const changeLabel = 'Change';
export const whyLabel = 'Why?';
export const doneLabel = 'Done';

// -- Step 0: run from Applications ---------------------------------------------------------

export type LocationStep = {
  title: string;
  body: string;
  button: string;
  later: string;
};

/** The screen before any flow when BloomGauge runs from its disk image, a temporary copy or
 * elsewhere (Updates.swift BloomAppLocation); null in Applications, when the location isn't
 * known (a browser, an older app) or after "Not now" (today's notice stays). */
export function locationStep(
  location: AppLocation | undefined,
  dismissed: boolean,
): LocationStep | null {
  if (dismissed || !location || location === 'applications') return null;
  return {
    title: 'Move BloomGauge to Applications',
    body:
      location === 'elsewhere'
        ? 'Updates work best from Applications.'
        : 'It has to run from Applications to keep working and update itself.',
    button: 'Move and reopen',
    later: 'Not now',
  };
}
/** Connect added the Mac, but the app couldn't open its dashboard here (an older app, or the
 * address isn't a private dashboard address). */
export const watchNotOpened = (name: string) =>
  `${name} is in All Macs, but its dashboard couldn’t open here. Check the address under Earnings → All Macs.`;
export const moveFailed =
  'BloomGauge couldn’t move itself. In Finder, drag it into Applications, then open it from there.';
