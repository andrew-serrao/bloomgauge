'use client';
// The Simple/Full choice (lib/view-mode.ts): one word kept in this browser's localStorage, shared
// by every place that reads it and by other windows of the same browser. Nothing here reaches
// the Mac or the network.
import { useSyncExternalStore } from 'react';
import {
  VIEW_MODE_KEY,
  readViewMode,
  writeViewMode,
  type ViewMode,
} from './view-mode';

const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) listener();
};
let mode: ViewMode | null = null;
let watching = false;
function watchOtherTabs() {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  window.addEventListener('storage', (event) => {
    if (event.key !== VIEW_MODE_KEY && event.key !== null) return;
    mode = null;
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

function load(): ViewMode {
  try {
    return readViewMode(localStorage.getItem(VIEW_MODE_KEY));
  } catch {
    return 'full'; // Storage blocked: Full, and a change lasts for this visit.
  }
}
export const getViewMode = (): ViewMode => (mode ??= load());
export function setViewMode(next: ViewMode) {
  if (next === getViewMode()) return;
  mode = next;
  try {
    localStorage.setItem(VIEW_MODE_KEY, writeViewMode(next));
  } catch {
    /* Optional: the choice lasts for this visit. */
  }
  notify();
}
/** A new Mac starts on Simple: nothing saved yet reads as Full (everyone who updates), so the
 * tour's setup step, which only a new Mac sees, saves Simple the moment it shows. Skipping the
 * tour keeps it. */
export function startOnSimple() {
  try {
    if (localStorage.getItem(VIEW_MODE_KEY) !== null) return;
  } catch {
    /* Storage blocked: the choice lasts for this visit. */
  }
  setViewMode('simple');
}
export const useViewMode = (): ViewMode =>
  useSyncExternalStore(subscribe, getViewMode, () => 'full');
