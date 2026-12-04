'use client';
// The pay chart's window (1 d, 3 d, 7 d or 30 d, Andrew Oct 22): one word kept in this browser's
// localStorage, shared by every place the chart is drawn (Overview, Analysis, and Control under
// Autopilot) and by other windows of the same browser, so the chart is the same chart wherever it
// appears. Nothing here reaches the Mac or the network.
import { useSyncExternalStore } from 'react';
import {
  DEFAULT_SCORE_WINDOW,
  scoreWindow,
  type ScoreWindow,
} from './model-scores';

export const PAY_WINDOW_KEY = 'bloom.pay-over-time.window';

const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) listener();
};
let current: ScoreWindow | null = null;
let watching = false;
/** Forget the window held in memory: the next read comes from storage again. */
export function resetPayWindow() {
  current = null;
}
function watchOtherTabs() {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  window.addEventListener('storage', (event) => {
    if (event.key !== PAY_WINDOW_KEY && event.key !== null) return;
    resetPayWindow();
    notify();
  });
}
export function subscribePayWindow(listener: () => void) {
  watchOtherTabs();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function load(): ScoreWindow {
  try {
    return scoreWindow(localStorage.getItem(PAY_WINDOW_KEY));
  } catch {
    return DEFAULT_SCORE_WINDOW; // Storage blocked: a day, and a change lasts for this visit.
  }
}
export const getPayWindow = (): ScoreWindow => (current ??= load());
export function setPayWindow(next: ScoreWindow) {
  if (next === getPayWindow()) return;
  current = next;
  try {
    localStorage.setItem(PAY_WINDOW_KEY, next);
  } catch {
    /* Optional: the choice lasts for this visit. */
  }
  notify();
}
/** [window, set]: the chart's window and the way to change it. */
export const usePayWindow = (): readonly [
  ScoreWindow,
  (next: ScoreWindow) => void,
] =>
  [
    useSyncExternalStore(
      subscribePayWindow,
      getPayWindow,
      () => DEFAULT_SCORE_WINDOW,
    ),
    setPayWindow,
  ] as const;
