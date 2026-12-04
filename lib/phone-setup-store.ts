'use client';
// The one shared copy for "Set up on your phone" (lib/phone-setup.ts): the person's choice to hide
// the Overview button (kept in this browser, like the tour: nothing is sent) and the facts about
// the two ways, read from the Mac. The Mac's window is the only place that can set up.
import { useEffect, useState, useSyncExternalStore } from 'react';
import { startChartPolling } from './chart-polling';
import {
  BROWSER_VIEW,
  BROWSER_VIEW_ACTION,
  BROWSER_VIEW_PATH,
  readBrowserView,
} from './browser-view';
import {
  PHONE_SETUP_KEY,
  freshPhoneSetupState,
  phoneNothingLeft,
  phoneSetupText,
  readPhoneFacts,
  readPhoneSetupState,
  writePhoneSetupState,
  type PhoneFacts,
  type PhoneSetupState,
} from './phone-setup';

const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) listener();
};
let state: PhoneSetupState | null = null;
const SERVER_STATE = freshPhoneSetupState();
let watching = false;
function subscribe(listener: () => void) {
  if (!watching && typeof window !== 'undefined') {
    watching = true;
    window.addEventListener('storage', (event) => {
      if (event.key !== PHONE_SETUP_KEY && event.key !== null) return;
      state = null;
      notify();
    });
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
function load(): PhoneSetupState {
  try {
    return readPhoneSetupState(localStorage.getItem(PHONE_SETUP_KEY));
  } catch {
    return freshPhoneSetupState(); // Storage blocked: this visit only.
  }
}
const getState = (): PhoneSetupState => (state ??= load());
export const usePhoneSetupState = (): PhoneSetupState =>
  useSyncExternalStore(subscribe, getState, () => SERVER_STATE);

/** "Hide this button" on the sheet. */
export function hidePhoneButton() {
  state = { hidden: true };
  try {
    localStorage.setItem(PHONE_SETUP_KEY, writePhoneSetupState(state));
  } catch {
    /* Optional: hidden for this visit. */
  }
  notify();
}

async function readJson(path: string, signal: AbortSignal): Promise<unknown> {
  try {
    const response = await fetch(path, { cache: 'no-store', signal });
    return response.ok ? await response.json() : null;
  } catch (error) {
    if (signal.aborted) throw error;
    return null;
  }
}

/**
 * What the Mac says about both ways, read every `intervalMs` while `active` (null until the first
 * answer, and when neither answers). One request each; the Settings rows keep their own. Going
 * inactive keeps the last answer. `untilSetUp`: stop reading for good once there is nothing left to offer (phoneNothingLeft).
 */
export function usePhoneFacts(
  active: boolean,
  intervalMs = 30_000,
  untilSetUp = false,
): PhoneFacts {
  const [facts, setFacts] = useState<PhoneFacts>(null);
  const [stopped, setStopped] = useState(false);
  useEffect(() => {
    if (!active || stopped || !BROWSER_VIEW) return;
    return startChartPolling({
      load: async (signal) =>
        readPhoneFacts(
          await readJson(BROWSER_VIEW_PATH, signal),
          await readJson('/api/remote', signal),
        ),
      onValue: (value) => {
        setFacts(value);
        if (untilSetUp && phoneNothingLeft(value)) setStopped(true);
      },
      onError: () => {},
      intervalMs,
      timeoutMs: 10_000,
    });
  }, [active, stopped, intervalMs, untilSetUp]);
  return facts;
}

/** Turn the private link on (the Mac's window only) and return it. */
export async function turnOnBrowserView(): Promise<string> {
  const response = await fetch(BROWSER_VIEW_PATH, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': BROWSER_VIEW_ACTION,
    },
    body: JSON.stringify({ action: 'set', on: true }),
    signal: AbortSignal.timeout(10_000),
  });
  const view = response.ok
    ? readBrowserView(await response.json().catch(() => null))
    : null;
  if (!view?.on || !view.link) throw Error(phoneSetupText.failed);
  return view.link;
}
