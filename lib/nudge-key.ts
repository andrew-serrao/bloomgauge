// Control → Now → Nudge key (native/nudge_key.py, GET/POST /api/nudge-key): the Darkbloom
// API key BloomGauge's stall test request uses, saved in this Mac's Keychain from here (Andrew,
// Oct 1: no Terminal), and "Test my Mac". Mac only: the phone doesn't show it.

export const NUDGE_KEY_PATH = '/api/nudge-key';
export const NUDGE_KEY_ACTION = 'nudge-key';
/** The section's id on Control → Now: "#nudge-key" in the address (the menu bar's "Set up
 * Test my Mac…", App.swift) or revealNudgeKey() opens and scrolls to it. */
export const NUDGE_KEY_SECTION = 'nudge-key';
/** Test my Mac outside the nudge key section (beta 55: Why not earning?, the Overview ⋯ menu,
 * the menu bar), with the key saved; without one, the button leads to the section. */
export const TEST_MY_MAC = 'Test my Mac';
export const SET_UP_TEST_MY_MAC = 'Set up Test my Mac…';
/** Darkbloom's "API console" page, where API keys are made (Darkbloom's console-ui
 * navigation, items.ts: /api-console). */
export const DARKBLOOM_API_CONSOLE =
  'https://console.darkbloom.dev/api-console';

export const NUDGE_WHY =
  'Lets BloomGauge send a test request through Darkbloom to wake routing when your Mac stops getting work.';
export const NUDGE_HOW =
  'Create a key with “My machine only” in Darkbloom’s API console, then paste it here. It stays in this Mac’s Keychain.';
export const QUESTIONS = {
  save: 'Save this key in your Mac’s Keychain? BloomGauge uses it only for test requests to this Mac.',
  remove:
    'Remove the key from your Keychain? BloomGauge then can’t send test requests through Darkbloom.',
  test: 'Send Darkbloom one test request for this Mac now?',
} as const;
export const CONFIRM_LABELS = {
  save: 'Save key',
  remove: 'Remove key',
  test: 'Send test',
} as const;
export type NudgeChange = keyof typeof QUESTIONS;

export type NudgeResult = 'worked' | 'busy' | 'rejected' | 'network';
export type NudgeTest =
  | { state: 'sending'; at: number; model: string }
  | {
      state: 'done';
      at: number;
      model: string;
      result: NudgeResult;
      label: string;
      text: string;
    };
export type NudgeKeyView = {
  /** False: not on this Mac's app (setup preview, a test build); the section hides. */
  available: boolean;
  /** Null: the Keychain couldn't be checked. */
  saved: boolean | null;
  test: NudgeTest | null;
  /** The earliest time the next test may go out, or null (now). */
  nextTestAt: number | null;
  at: number;
  /** The owner's phone (1.60): Test my Mac only; the key is saved or removed on the Mac. */
  remote?: boolean;
};

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown, limit: number): v is string =>
  typeof v === 'string' && v.length <= limit;
const RESULTS: readonly string[] = ['worked', 'busy', 'rejected', 'network'];

function validTest(v: unknown): v is NudgeTest {
  if (!record(v) || !finite(v.at) || !text(v.model, 300)) return false;
  if (v.state === 'sending') return true;
  return (
    v.state === 'done' &&
    typeof v.result === 'string' &&
    RESULTS.includes(v.result) &&
    text(v.label, 60) &&
    text(v.text, 400)
  );
}

/** The view from GET/POST /api/nudge-key, or null when the reply doesn't fit. */
export function readNudgeKey(value: unknown): NudgeKeyView | null {
  if (!record(value)) return null;
  const ok =
    typeof value.available === 'boolean' &&
    (value.saved === null || typeof value.saved === 'boolean') &&
    (value.test === null || validTest(value.test)) &&
    (value.nextTestAt === null || finite(value.nextTestAt)) &&
    finite(value.at) &&
    (value.remote === undefined || typeof value.remote === 'boolean');
  return ok ? (value as NudgeKeyView) : null;
}

/** A pasted key that could be one (native nudge_key.KEY_SHAPE); the Mac checks it again. */
export function looksLikeKey(pasted: string): boolean {
  const key = pasted.trim();
  return (
    /^[A-Za-z0-9][A-Za-z0-9._-]{19,255}$/.test(key) &&
    !key.startsWith('eigeninference-pt-')
  );
}
/** The phone with no key saved yet: the key goes in the Mac's Keychain, so it's set there. */
export const NUDGE_PHONE_SETUP =
  'Test my Mac needs its key. Set it up in BloomGauge on your Mac.';
export const KEY_SHAPE_HINT =
  'That doesn’t look like a Darkbloom API key. Copy the whole key (it starts with sk-db-) and paste it again.';

export function changeRequest(
  change: NudgeChange,
  key: string,
  requestId: string,
) {
  if (change === 'save')
    return { action: 'save', key: key.trim(), confirmed: true };
  if (change === 'remove') return { action: 'remove', confirmed: true };
  return { action: 'test', requestId, confirmed: true };
}

/** What a Test my Mac button outside the section says: the test with a key, the way to the
 * section without one (or while the Keychain couldn't be checked). Null on the phone and
 * wherever this Mac's app isn't the one answering: no button. */
export function testButtonLabel(view: NudgeKeyView | null): string | null {
  if (!view?.available) return null;
  return view.saved ? TEST_MY_MAC : SET_UP_TEST_MY_MAC;
}

/** The line under Test my Mac: on its way, or the last result in plain words. */
export function testLine(
  view: NudgeKeyView,
  clock: (at: number) => string,
): string | null {
  const t = view.test;
  if (!t) return null;
  if (t.state === 'sending')
    return 'Sending a test request… Darkbloom can take up to 90 seconds.';
  return `${t.label} · ${clock(t.at)} · ${t.text}`;
}

/** Why Test my Mac waits (a test request went out in the last 2 minutes), or null. */
export function testWait(
  view: NudgeKeyView,
  now: number,
  clock: (at: number) => string,
): string | null {
  if (view.test?.state === 'sending') return null;
  return view.nextTestAt != null && view.nextTestAt > now
    ? `Test again at ${clock(view.nextTestAt)}.`
    : null;
}
