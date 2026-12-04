'use client';
// One shared reading of the switch readout (1.61 G1). The Control card, the Overview strip,
// the header light, the MODEL pill and the other "is a model ready?" screens all read the
// `switchReadout` that GET /api/model-control carries, so they share one poll (the way
// lib/shared-get.ts shares a request) and always agree: none keeps its own rule or its own
// copy. The poll runs only while something shows it (the screen is active and the page is
// visible), about every 2 s on Control or while a switch is live, slower elsewhere.
//
// A reading older than STALE_AFTER_MS (the connection dropped) counts as no reading: the
// screens then show nothing from the readout and the older rules stay in force. A response
// without a readable `switchReadout` (an older collector) reads as no readout the same way.
import { useEffect, useSyncExternalStore } from 'react';
import { startChartPolling } from './chart-polling';
import { readStatusJSON } from './connection-status';
import {
  isLive,
  readSwitchReadout,
  type SwitchReadout,
} from './switch-readout';

const ENDPOINT = '/api/model-control';

/** Who is asking, which sets how often to look. */
export type ReadoutPace = 'card' | 'strip' | 'header';
export const PACE_MS: Record<ReadoutPace, number> = {
  card: 2000,
  strip: 4000,
  header: 8000,
};
/** While a switch is running every screen follows it closely. */
export const LIVE_POLL_MS = 2000;
/** A reading this old, with nothing newer, is not trusted. */
export const STALE_AFTER_MS = 30000;

/** How often to poll for the screens that want a reading, or null when none does. */
export function pollInterval(paces: readonly ReadoutPace[], live: boolean) {
  if (!paces.length) return null;
  const fastest = Math.min(...paces.map((pace) => PACE_MS[pace]));
  return live ? Math.min(fastest, LIVE_POLL_MS) : fastest;
}

/** A reading of the readout, and when it arrived here (this device's clock, for macNow). */
export type ReadoutReading = {
  readout: SwitchReadout;
  receivedAtMs: number;
};
type Held = {
  reading: ReadoutReading | null;
  receivedAtMs: number;
  stale: boolean;
};

export const readingIsStale = (receivedAtMs: number, nowMs: number) =>
  nowMs - receivedAtMs >= STALE_AFTER_MS;

let held: Held | null = null;
const listeners = new Set<() => void>();
const wants = new Set<{ pace: ReadoutPace }>();
let stopPolling: (() => void) | null = null;
let polledEvery: number | null = null;
let staleTimer: ReturnType<typeof setTimeout> | undefined;

function notify() {
  for (const listener of listeners) listener();
}

function publish(next: Held) {
  held = next;
  clearTimeout(staleTimer);
  staleTimer = setTimeout(() => {
    if (held === next) {
      held = { ...next, stale: true };
      notify();
    }
  }, STALE_AFTER_MS + 50);
  notify();
  sync();
}

/** Start, retime or stop the poll to match who is asking and whether a switch is live. */
function sync() {
  const live =
    !!held?.reading && !held.stale && isLive(held.reading.readout.kind);
  const every = pollInterval(
    [...wants].map((want) => want.pace),
    live,
  );
  if (every === polledEvery) return;
  stopPolling?.();
  stopPolling = null;
  polledEvery = every;
  if (every == null) return;
  stopPolling = startChartPolling({
    issueContext: 'models',
    intervalMs: every,
    timeoutMs: 10000,
    load: async (signal) => {
      const response = await fetch(ENDPOINT, { cache: 'no-store', signal });
      return readStatusJSON(response, 'Model status');
    },
    onValue: (value) => {
      const body =
        value && typeof value === 'object'
          ? (value as Record<string, unknown>)
          : {};
      const readout = readSwitchReadout(body.switchReadout);
      const receivedAtMs = Date.now();
      publish({
        reading: readout ? { readout, receivedAtMs } : null,
        receivedAtMs,
        stale: false,
      });
    },
    // A failed poll keeps the last reading until it goes stale; the connection notices
    // elsewhere already say so.
    onError: () => {},
  });
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The shared reading, or null when there is none to trust: nothing arrived yet, the
 * collector sends no readout, the payload was malformed, or the last one is stale. */
export const currentReadoutReading = (): ReadoutReading | null =>
  held && !held.stale ? held.reading : null;

/** Tests only: stop polling and forget the reading. */
export function resetSwitchReadout() {
  wants.clear();
  sync();
  clearTimeout(staleTimer);
  held = null;
  notify();
}

/** Ask for readings at `pace` until the returned function is called. */
export function watchSwitchReadout(pace: ReadoutPace): () => void {
  const want = { pace };
  wants.add(want);
  sync();
  return () => {
    wants.delete(want);
    sync();
  };
}

/** The shared reading without asking for a poll: whatever another screen's poll brought,
 * if it is fresh. For lines that sit on a screen that already polls (the header does, on
 * every screen). */
export const useReadoutReading = (): ReadoutReading | null =>
  useSyncExternalStore(subscribe, currentReadoutReading, () => null);

/** The shared reading for a screen. `enabled` is false while the screen is hidden or
 * paused: it then asks for no poll (it still sees what another screen's poll brought, if
 * that is fresh). */
export function useSwitchReadout(
  pace: ReadoutPace,
  enabled: boolean,
): ReadoutReading | null {
  useEffect(
    () => (enabled ? watchSwitchReadout(pace) : undefined),
    [pace, enabled],
  );
  return useReadoutReading();
}
