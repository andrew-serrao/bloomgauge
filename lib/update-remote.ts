// The phone's view of this Mac's update (native/update_remote.py): "An update is waiting on
// this Mac" and Install now, the same install as the Mac's Install Update Now. It restarts
// BloomGauge on the Mac (Darkbloom keeps running) and is refused while a model switch,
// warm-up, queued switch or Darkbloom command runs. Every other update action stays on the Mac.
// This file imports nothing, so node's test runner loads it directly.

export const UPDATE_INSTALL_PATH = '/api/update/install';
export const UPDATE_INSTALL_ACTION = 'update-install';

/** GET /api/update/install (update_guard.py NativeUpdateState.phone_view). */
export type PhoneUpdate = {
  /** This page is the phone's (the card shows only there). */
  remote: boolean;
  /** A downloaded update waits on the Mac. */
  waiting: boolean;
  /** The Mac app's update status (lib/update-status.ts); null before it has said. */
  status: string | null;
  waitingHours: number | null;
  /** Install now was asked for and the Mac hasn't picked it up yet. */
  asked: boolean;
};

const statuses = [
  'idle',
  'checking',
  'update-available',
  'up-to-date',
  'error',
  'blocked',
  'ready-to-install',
  'installing',
];

export function readPhoneUpdate(value: unknown): PhoneUpdate | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.remote !== 'boolean' ||
    typeof v.waiting !== 'boolean' ||
    typeof v.asked !== 'boolean' ||
    !(
      v.status === null ||
      (typeof v.status === 'string' && statuses.includes(v.status))
    ) ||
    !(
      v.waitingHours === null ||
      (Number.isInteger(v.waitingHours) &&
        (v.waitingHours as number) >= 0 &&
        (v.waitingHours as number) <= 9999)
    )
  )
    return null;
  return {
    remote: v.remote,
    waiting: v.waiting,
    status: v.status as string | null,
    waitingHours: v.waitingHours as number | null,
    asked: v.asked,
  };
}

export const phoneUpdateWords = {
  title: 'An update is waiting on this Mac',
  body: 'BloomGauge installs it on its own at a quiet moment. Install now restarts BloomGauge on the Mac. Darkbloom keeps running.',
  button: 'Install now',
  asked:
    'Asked your Mac to install it. BloomGauge restarts within a minute or two. Darkbloom keeps running.',
  installing:
    'Installing on your Mac. BloomGauge restarts in a few seconds. Darkbloom keeps running.',
  postponed:
    'Your Mac postponed the update because a model change was running or couldn’t be checked. It installs on its own when that’s done, or try Install now again in a few minutes.',
  failed: 'Your Mac could not be asked. Try again in a moment.',
} as const;

/** The card on the phone's Overview, or null: not the phone, or no update waits. `refusal`:
 * the Mac's words for a refused Install now (shown until the next press). */
export function phoneUpdateCard(
  view: PhoneUpdate | null,
  refusal: string | null = null,
): { title: string; line: string; canInstall: boolean } | null {
  if (!view || !view.remote) return null;
  if (view.status === 'installing')
    return {
      title: phoneUpdateWords.title,
      line: phoneUpdateWords.installing,
      canInstall: false,
    };
  if (!view.waiting) return null;
  if (view.asked)
    return {
      title: phoneUpdateWords.title,
      line: phoneUpdateWords.asked,
      canInstall: false,
    };
  return {
    title: phoneUpdateWords.title,
    line:
      refusal ??
      (view.status === 'blocked'
        ? phoneUpdateWords.postponed
        : phoneUpdateWords.body),
    canInstall: true,
  };
}

/** The refusal's words from POST's reply (update_remote.py: the hard holds' plain words). */
export function refusalOf(value: unknown): string | null {
  const error =
    value && typeof value === 'object' && !Array.isArray(value)
      ? (value as Record<string, unknown>).error
      : null;
  return typeof error === 'string' && error.trim() && error.length <= 300
    ? error.trim()
    : null;
}
