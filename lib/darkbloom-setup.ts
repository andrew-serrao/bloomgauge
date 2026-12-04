// "Finish setting up Darkbloom": the Overview card for a Mac that hasn't served yet
// (native/darkbloom_setup.py, the snapshot's `darkbloomSetup`), where BloomGauge's own setup
// doesn't run (a Darkbloom build it leaves alone, a blocked Mac, the phone). Each step ticks by
// itself. No Terminal or darkbloom commands (Andrew, Oct 1): plain words and the in-app actions
// (Software Update, Sign in to Darkbloom), else "install Darkbloom from darkbloom.dev".

export type DarkbloomSetupSteps = {
  installed: boolean;
  signedIn: boolean;
  modelDownloaded: boolean;
  started: boolean;
  approved: boolean;
};
/** The model setup downloads and starts (null: the catalog isn't known yet). */
export type SetupModel = {
  id: string;
  /** Darkbloom's display name ("Gemma 4 26B"), for prose. */
  name?: string;
  sizeGB: number;
  downloaded: boolean;
};
export type DarkbloomSetupView = {
  show: boolean;
  steps: DarkbloomSetupSteps;
  model: SetupModel | null;
  /** This Mac's macOS version ("26.6"), or null. */
  macOS: string | null;
};

/** Same rule as the collector (native/darkbloom_setup.model_id_ok). */
const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$/;

function readModel(value: unknown): SetupModel | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  return typeof v.id === 'string' &&
    MODEL_ID.test(v.id) &&
    typeof v.sizeGB === 'number' &&
    Number.isFinite(v.sizeGB) &&
    v.sizeGB > 0 &&
    typeof v.downloaded === 'boolean'
    ? {
        id: v.id,
        ...(typeof v.name === 'string' &&
        /^[^<>\u0000-\u001f]{1,80}$/.test(v.name)
          ? { name: v.name }
          : {}),
        sizeGB: v.sizeGB,
        downloaded: v.downloaded,
      }
    : null;
}

const STEP_KEYS = [
  'installed',
  'signedIn',
  'modelDownloaded',
  'started',
  'approved',
] as const;

export function readDarkbloomSetup(value: unknown): DarkbloomSetupView | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  const steps = v.steps as Record<string, unknown> | null;
  if (
    typeof v.show !== 'boolean' ||
    !steps ||
    typeof steps !== 'object' ||
    Array.isArray(steps) ||
    STEP_KEYS.some((key) => typeof steps[key] !== 'boolean')
  )
    return null;
  return {
    show: v.show,
    steps: Object.fromEntries(
      STEP_KEYS.map((key) => [key, steps[key] as boolean]),
    ) as DarkbloomSetupSteps,
    model: readModel(v.model),
    macOS:
      typeof v.macOS === 'string' && /^\d{1,3}(\.\d{1,3}){0,2}$/.test(v.macOS)
        ? v.macOS
        : null,
  };
}

/** Andrew (Sep 30): below macOS 27, update first (Darkbloom's installer would add a
 * device-management profile). Only before Darkbloom is installed: a Mac already set up on
 * 26 isn't nagged. */
export function updateMacFirst(view: DarkbloomSetupView): boolean {
  const major = Number(view.macOS?.split('.')[0]);
  return (
    !view.steps.installed && Number.isInteger(major) && major > 0 && major < 27
  );
}

/** The card's line after "This Mac earns once Darkbloom runs on it.": plain words only.
 * `inApp`: this page can run BloomGauge's own setup (the Mac; not the phone). */
export function checklistIntro(updateFirst: boolean, inApp: boolean): string {
  if (updateFirst)
    return 'Update macOS first; then BloomGauge sets Darkbloom up for you.';
  return inApp
    ? 'Each step ticks by itself.'
    : 'Set it up in BloomGauge on your Mac. Each step ticks by itself.';
}

/** A model id as people read it: "gemma-4-26b-qat-4bit" (no organisation prefix). */
export const modelName = (id: string) => id.split('/').pop() || id;
/** How prose names the model: its display name, else the id without its organisation. */
export const modelLabel = (model: SetupModel) =>
  model.name || modelName(model.id);

export type ChecklistRow = {
  id: 'macos' | 'installed' | 'signedIn' | 'running' | 'approved';
  done: boolean;
  title: string;
  /** One plain line: what the step does, and how long it takes. */
  detail: string;
};

/** The macOS step's line. With the macOS 27 rule on (lib/macos27.ts NEW_SETUP_REQUIRES_27,
 * passed by the caller) Darkbloom routes no new Mac below 27, so the profile line goes (BK
 * Onboarding, Oct 7: "Update to macOS 27 first. Darkbloom only sends work to new Macs on macOS
 * 27 or later."; the title says the first half). */
export const macosStepDetail = (requires27: boolean) =>
  requires27
    ? 'Darkbloom only sends work to new Macs on macOS 27 or later. BloomGauge opens again after the restart.'
    : 'On macOS 26, Darkbloom’s installer adds a device-management profile and asks for your password; macOS 27 skips both. BloomGauge opens again after the restart.';

/** Four steps: install, sign in, download and start (one step: Darkbloom's `start` does
 * both), and Darkbloom's approval. */
export function darkbloomChecklist(
  steps: DarkbloomSetupSteps,
  model: SetupModel | null = null,
  updateFirst = false,
  requires27 = false,
): ChecklistRow[] {
  const name = model ? modelLabel(model) : null;
  return [
    ...(updateFirst
      ? [
          {
            id: 'macos' as const,
            done: false,
            title: 'Update to macOS 27 first',
            detail: macosStepDetail(requires27),
          },
        ]
      : []),
    {
      id: 'installed',
      done: steps.installed,
      title: steps.installed ? 'Darkbloom installed' : 'Install Darkbloom',
      detail: steps.installed
        ? 'Darkbloom is on this Mac.'
        : 'Downloads Darkbloom into your home folder and checks its signature. About a minute.',
    },
    {
      id: 'signedIn',
      done: steps.signedIn,
      title: steps.signedIn ? 'Signed in' : 'Sign in to Darkbloom',
      detail: steps.signedIn
        ? 'This Mac is linked to your Darkbloom account.'
        : 'Opens your browser to sign in (or create an account) and approve this Mac. About 2 minutes.',
    },
    {
      id: 'running',
      done: steps.started,
      title: steps.started
        ? 'Darkbloom running'
        : model?.downloaded || (!model && steps.modelDownloaded)
          ? `Start ${name ?? 'Darkbloom'}`
          : model
            ? `Download and start ${name} (${model.sizeGB} GB)`
            : 'Download and start a model',
      detail: steps.started
        ? 'Darkbloom is serving a model on this Mac.'
        : model?.downloaded || (!model && steps.modelDownloaded)
          ? 'Starts serving the model on this Mac. Under a minute.'
          : model
            ? 'The download often takes 10–60 minutes, then it starts serving. BloomGauge chose it for this Mac.'
            : 'Downloads a model (6–30 GB: often 10–60 minutes), then starts serving.',
    },
    {
      id: 'approved',
      done: steps.approved,
      title: steps.approved
        ? 'Approved by Darkbloom'
        : 'Darkbloom approves this Mac',
      detail:
        'Nothing to do: Darkbloom checks this Mac before it sends paid work. Usually a few minutes, sometimes a few hours.',
    },
  ];
}

/** The card's heading line: how far along this Mac is. */
export function checklistProgress(
  steps: DarkbloomSetupSteps,
  updateFirst = false,
): string {
  const rows = darkbloomChecklist(steps, null, updateFirst);
  return `${rows.filter((row) => row.done).length} of ${rows.length} done`;
}

/** "Hide" for the card, saved in this browser (a Mac used only as a viewer). */
export const setupHiddenKey = 'bloom-darkbloom-setup-hidden-v1';
export const darkbloomSetupAnchor = 'darkbloom-setup';

/** What Overview's Darkbloom area shows (getting-ready.tsx sets it, onScreenFor). The Earnings
 * notice and "See the setup steps" read it on every screen. */
export type SetupCardState = {
  /** The setup card on screen: Getting ready, the consent, or the checklist. */
  card: 'getting-ready' | 'consent' | 'checklist' | null;
  /** None on screen, but the checklist opens on request: hidden by the person, or a Mac that
   * served before (an existing user whose login went missing). */
  openable: boolean;
  /** Overview hasn't read this Mac's setup yet: a card may be seconds away. */
  pending: boolean;
};
export const SETUP_CARD_PENDING: SetupCardState = {
  card: null,
  openable: false,
  pending: true,
};
let onScreen = SETUP_CARD_PENDING;
const onScreenListeners = new Set<() => void>();
/** The one copy, for useSyncExternalStore. */
export const setupCardScreen = {
  get: (): SetupCardState => onScreen,
  set: (next: SetupCardState) => {
    if (
      next.card === onScreen.card &&
      next.openable === onScreen.openable &&
      next.pending === onScreen.pending
    )
      return;
    onScreen = next;
    for (const listener of onScreenListeners) listener();
  },
  subscribe: (listener: () => void) => {
    onScreenListeners.add(listener);
    return () => {
      onScreenListeners.delete(listener);
    };
  },
};

/** The collector's words when this Mac has no Darkbloom login (native/collector.py). */
export const MISSING_LOGIN = 'No Darkbloom login found';

/** Earnings' error notice. A missing login isn't news while a setup card is on screen: a new
 * Mac has none by design, and the card's sign-in step says so. Nor while Overview first reads
 * the setup of a Mac that hasn't served yet (its card is seconds away). With no card, as for a
 * Mac that served before and lost its login, it shows as always; so does every other error. */
export function earningsErrorShown(
  error: string | null | undefined,
  setupCard: SetupCardState,
  unserved: boolean,
): boolean {
  if (!error) return false;
  if (!error.startsWith(MISSING_LOGIN)) return true;
  return !setupCard.card && !(setupCard.pending && unserved);
}

/** Where "See the setup steps" lands: the setup card on screen; else the checklist, opened
 * (hidden, or the Mac served before); else, while Overview first reads, the card that appears.
 * Null: nothing to land on, so the link hides rather than do nothing. */
export function setupStepsTarget(
  setupCard: SetupCardState,
): 'getting-ready' | 'consent' | 'checklist' | 'pending' | null {
  if (setupCard.card) return setupCard.card;
  if (setupCard.openable) return 'checklist';
  return setupCard.pending ? 'pending' : null;
}

/** "Darkbloom needs setup" elsewhere links here: Earnings → Overview, card open and in view. */
export const SHOW_DARKBLOOM_SETUP_EVENT = 'bloom-show-darkbloom-setup';
export const seeSetupSteps = 'See the setup steps';
/** How long a press waits for its card (Overview's first read takes a second or two). */
export const SETUP_REQUEST_SECONDS = 10;
let requestedAt: number | null = null;

/** Opens Overview and asks the setup card on screen to answer (the checklist shows itself
 * first, even if hidden or once served). A card that appears within SETUP_REQUEST_SECONDS,
 * once Overview has read the setup, answers too. */
export function showDarkbloomSetup(
  navigate: (screen: 'overview') => void,
  scope: Pick<Window, 'dispatchEvent' | 'setTimeout'> = window,
  now = Date.now(),
) {
  requestedAt = now;
  navigate('overview');
  // After the screen switch has restored its scroll position.
  scope.setTimeout(
    () => scope.dispatchEvent(new Event(SHOW_DARKBLOOM_SETUP_EVENT)),
    0,
  );
}

/** For the card on screen: true once per press, while it's fresh. */
export function takeSetupRequest(now = Date.now()): boolean {
  const at = requestedAt;
  requestedAt = null;
  return at != null && now >= at && now - at < SETUP_REQUEST_SECONDS * 1000;
}
