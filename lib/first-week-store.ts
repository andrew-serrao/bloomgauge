'use client';
// "Hide this card" on the first-week card (lib/first-week.ts): one yes/no kept in this browser's
// localStorage, shared by every place that reads it and by other windows of the same browser.
// Nothing here reaches the Mac or the network, and nothing about it is counted.
import { useSyncExternalStore } from 'react';
import {
  FIRST_WEEK_KEY,
  readFirstWeekHidden,
  writeFirstWeekHidden,
} from './first-week';

const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) listener();
};
let hidden: boolean | null = null;
let watching = false;
function watchOtherTabs() {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  // Another window hid the card, or the tour was reset there: read it again.
  window.addEventListener('storage', (event) => {
    if (event.key !== FIRST_WEEK_KEY && event.key !== null) return;
    hidden = null;
    notify();
  });
}
function subscribe(listener: () => void) {
  watchOtherTabs();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function load(): boolean {
  try {
    return readFirstWeekHidden(localStorage.getItem(FIRST_WEEK_KEY));
  } catch {
    return false; // Storage blocked: the card shows, and a hide lasts for this visit.
  }
}
export const getFirstWeekHidden = (): boolean => (hidden ??= load());
function save(next: boolean) {
  if (next === getFirstWeekHidden()) return;
  hidden = next;
  try {
    localStorage.setItem(FIRST_WEEK_KEY, writeFirstWeekHidden(next));
  } catch {
    /* Optional: the choice lasts for this visit. */
  }
  notify();
}
/** Whether the card was hidden. Before the page is live it reads as hidden: nothing flashes. */
export const useFirstWeekHidden = (): boolean =>
  useSyncExternalStore(subscribe, getFirstWeekHidden, () => true);

/** "Hide this card". */
export const hideFirstWeek = () => save(true);
/** Show the card again (resetTour in lib/tour-store.ts calls it with the welcome card). */
export const resetFirstWeek = () => save(false);
