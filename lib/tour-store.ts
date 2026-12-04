'use client';
// The tour's one shared copy: the person's progress (lib/tour-state.ts, kept in
// this browser) and the request to open the tour. The More row, the Overview menu, the welcome
// card and the "Tour this screen" link all call openTour(); the one sheet in app/page.tsx reads
// the request. Nothing here reaches the Mac or the network.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  ALL_TOUR_CHAPTERS,
  tourFullRoute,
  tourScreenRoute,
  type TourStepRef,
} from './tour-content';
import { resetFirstWeek } from './first-week-store';
import {
  TOUR_STATE_KEY,
  freshTourState,
  readTourState,
  setupTourOffered,
  withChapterDone,
  welcomeWanted,
  withTourSkipped,
  withTourStarted,
  withWelcomeLater,
  writeTourState,
  type TourState,
} from './tour-state';

const listeners = new Set<() => void>();
const notify = () => {
  for (const listener of listeners) listener();
};
let watching = false;
function watchOtherTabs() {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  // Another window changed the progress (reset, finished a chapter): read it again.
  window.addEventListener('storage', (event) => {
    if (event.key !== TOUR_STATE_KEY && event.key !== null) return;
    state = null;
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

// --- progress --------------------------------------------------------------------------
let state: TourState | null = null;
const SERVER_STATE = freshTourState();
function load(): TourState {
  try {
    return readTourState(
      localStorage.getItem(TOUR_STATE_KEY),
      ALL_TOUR_CHAPTERS.map((chapter) => chapter.id),
    );
  } catch {
    return freshTourState(); // Storage blocked: this visit only.
  }
}
export const getTourState = (): TourState => (state ??= load());
function save(next: TourState) {
  if (next === getTourState()) return;
  state = next;
  try {
    localStorage.setItem(TOUR_STATE_KEY, writeTourState(next));
  } catch {
    /* Optional: the progress lasts for this visit. */
  }
  notify();
}
export const useTourState = (): TourState =>
  useSyncExternalStore(subscribe, getTourState, () => SERVER_STATE);
/** Whether the welcome card is wanted now: new, or a "Later" that has run out by itself. */
export const useTourWelcomeWanted = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => welcomeWanted(getTourState(), Date.now()),
    () => false,
  );

/** "Later" on the welcome card. */
export const hideTourWelcome = () =>
  save(withWelcomeLater(getTourState(), Date.now()));
/** "Skip for now" on the setup step: the welcome card never shows; the tour stays under More. */
export const skipTourWelcome = () => save(withTourSkipped(getTourState()));
/** A chapter (by id) was seen to the end. */
export const finishTourChapter = (chapter: string) =>
  save(withChapterDone(getTourState(), chapter));
/** Start over as a new person would: the welcome card shows again, no chapter is done, and a
 * hidden first-week card (lib/first-week-store.ts) comes back while the Mac is in its first week.
 * No button calls it; the tests do. */
export const resetTour = () => {
  save(freshTourState());
  resetFirstWeek();
};

// --- opening ---------------------------------------------------------------------------
export type TourRequest = {
  /** Changes with every request, so the sheet starts over even if it is already open. */
  id: number;
  route: TourStepRef[];
  /** The route is one screen's steps, not the whole tour. */
  screenOnly: boolean;
  /** Where in the route to begin. */
  at: number;
};
let request: TourRequest | null = null;
let requests = 0;

/**
 * Open the tour: all of it, from a chapter, or only the steps about one screen. Opening it
 * from anywhere finishes the welcome card's job.
 */
export function openTour(options?: { chapter?: number; screen?: string }) {
  const screenOnly = options?.screen != null;
  const route = screenOnly
    ? tourScreenRoute(options!.screen!)
    : tourFullRoute();
  if (!route.length) return;
  const first =
    options?.chapter == null
      ? 0
      : route.findIndex((ref) => ref.chapter === options.chapter);
  request = { id: ++requests, route, screenOnly, at: Math.max(0, first) };
  save(withTourStarted(getTourState()));
  notify();
}
export function closeTour() {
  request = null;
  notify();
}
export const getTourRequest = (): TourRequest | null => request;
export const useTourRequest = (): TourRequest | null =>
  useSyncExternalStore(subscribe, getTourRequest, () => null);

// --- the setup step ----------------------------------------------------------------------

/**
 * The tour as a step of first-launch setup (components/dashboard/first-launch.tsx): asked once,
 * before the setup screens, with Skip beside Start. `active`: setup is open and the Applications
 * step before it is done. Start opens the sheet and the step stays until the sheet closes (the
 * answer is saved the moment the tour opens, which alone would end the step under it). Skip
 * saves the answer and the step ends. Either way it is not asked again on this Mac, and nothing
 * leaves it: the answer is the same localStorage as the progress.
 */
export function useSetupTourStep(active: boolean) {
  const state = useTourState();
  const request = useTourRequest();
  const [touring, setTouring] = useState(false);
  const opened = useRef(false);
  useEffect(() => {
    if (!touring) return;
    if (request) opened.current = true;
    else if (opened.current) {
      opened.current = false;
      setTouring(false);
    }
  }, [touring, request]);
  return {
    show: active && (touring || setupTourOffered(state)),
    start: () => {
      openTour();
      setTouring(getTourRequest() !== null);
    },
    skip: skipTourWelcome,
  };
}
