// Pull to refresh on the phone layout: the gesture and what its indicator shows.
// Pure functions; components/dashboard/pull-to-refresh.tsx feeds them touch events
// and lib/refresh-signal's state. Releasing past the threshold asks every card on
// screen to refetch at once. It never reloads the page.
import type { RefreshOutcome, RefreshState } from './refresh-signal';

export const PULL = {
  /** Finger travel (px) before the direction is decided. */
  slop: 8,
  /** Damped pull (px) that arms the refresh: about 110 px of finger travel. */
  threshold: 60,
  /** The damped pull approaches this and never passes it. */
  max: 140,
  /** Where the indicator rests while refreshing (and always, with reduced motion). */
  rest: 60,
  /** Down must beat sideways by this much, so a sideways swipe never pulls. */
  vertical: 1.2,
  /** A spinner that flashes for 50 ms reads as a glitch: show it at least this long. */
  minSpinMs: 600,
  /** How long "Updated" stays before the indicator tucks away. */
  doneMs: 1300,
} as const;

export type PullPhase = 'idle' | 'pulling' | 'armed';
export type PullGesture = {
  phase: PullPhase;
  /** One finger came down at the top of the page, outside charts, strips and dialogs. */
  tracking: boolean;
  /** The gesture is a pull: native scrolling is held off until the finger lifts. */
  engaged: boolean;
  startX: number;
  startY: number;
  /** Damped pull distance (px). */
  distance: number;
};
export const idlePull: PullGesture = {
  phase: 'idle',
  tracking: false,
  engaged: false,
  startX: 0,
  startY: 0,
  distance: 0,
};

/** iOS-style rubber band: follows the finger at first, then stiffens toward max. */
export const rubberBand = (px: number, max: number = PULL.max) =>
  px <= 0 ? 0 : max * (1 - 1 / (px / max + 1));

export function pullStart(
  _gesture: PullGesture,
  touch: {
    x: number;
    y: number;
    touches: number;
    /** The scroll root is at its very top. */
    atTop: boolean;
    /** The finger is on a chart, a sideways strip, a field, or a dialog is open. */
    blocked: boolean;
    /** A refresh is already running. */
    busy: boolean;
  },
): PullGesture {
  if (touch.touches !== 1 || !touch.atTop || touch.blocked || touch.busy)
    return idlePull;
  return { ...idlePull, tracking: true, startX: touch.x, startY: touch.y };
}

export function pullMove(
  gesture: PullGesture,
  touch: {
    x: number;
    y: number;
    touches: number;
    atTop: boolean;
    /** False once the browser has started scrolling: then the gesture is not ours. */
    cancelable: boolean;
  },
): { gesture: PullGesture; prevent: boolean } {
  if (!gesture.tracking) return { gesture, prevent: false };
  // A second finger (pinch) ends the pull without refreshing.
  if (touch.touches !== 1) return { gesture: idlePull, prevent: false };
  const dx = touch.x - gesture.startX,
    dy = touch.y - gesture.startY;
  if (!gesture.engaged) {
    if (!touch.atTop) return { gesture: idlePull, prevent: false };
    if (Math.abs(dx) < PULL.slop && Math.abs(dy) < PULL.slop)
      return { gesture, prevent: false };
    const down = dy >= PULL.slop && dy > Math.abs(dx) * PULL.vertical;
    // Up (scrolling the page), sideways, or already scrolling natively: let it go.
    if (!down || !touch.cancelable)
      return { gesture: idlePull, prevent: false };
  }
  const distance = rubberBand(dy - PULL.slop);
  const next: PullGesture = {
    ...gesture,
    engaged: true,
    distance,
    phase: distance >= PULL.threshold ? 'armed' : 'pulling',
  };
  return { gesture: next, prevent: touch.cancelable };
}

/** The finger lifted: refresh only from past the threshold. */
export function pullEnd(gesture: PullGesture): {
  gesture: PullGesture;
  refresh: boolean;
} {
  return {
    gesture: idlePull,
    refresh: gesture.engaged && gesture.phase === 'armed',
  };
}

/** The system took the touch (a call, a dialog, the app switcher): never refresh. */
export const pullCancel = (_gesture: PullGesture): PullGesture => idlePull;

export type PullViewPhase =
  | 'hidden'
  | 'pulling'
  | 'armed'
  | 'refreshing'
  | 'done';
export type PullView = {
  phase: PullViewPhase;
  /** How far below the header the indicator sits (px). */
  offset: number;
  /** 0–1 toward the threshold (the ring around the arrow). */
  progress: number;
  label: string;
  /** For screen readers; empty while the finger is still pulling. */
  announce: string;
  tone: 'neutral' | 'ok' | 'warn';
  /** When the view changes on its own (ms), so the component can re-render then. */
  nextChangeAt: number | null;
};

export function refreshResultLabel(outcome: RefreshOutcome | null): {
  label: string;
  tone: 'ok' | 'warn';
} {
  if (!outcome || outcome.failed === 0) return { label: 'Updated', tone: 'ok' };
  if (outcome.ok === 0)
    return { label: 'Couldn’t refresh. Retrying.', tone: 'warn' };
  return { label: 'Partly updated. Retrying the rest.', tone: 'warn' };
}

/** What the indicator shows now. With reduced motion it does not follow the finger:
 * it appears in place and only its ring, arrow and label change. */
export function pullView(
  gesture: PullGesture,
  refresh: RefreshState,
  now: number,
  reducedMotion: boolean,
): PullView {
  if (gesture.engaged) {
    const armed = gesture.phase === 'armed';
    return {
      phase: armed ? 'armed' : 'pulling',
      offset: reducedMotion ? PULL.rest : gesture.distance,
      progress: Math.min(1, gesture.distance / PULL.threshold),
      label: armed ? 'Release to refresh' : 'Pull to refresh',
      announce: '',
      tone: 'neutral',
      nextChangeAt: null,
    };
  }
  const spinUntil = refresh.startedAt + PULL.minSpinMs;
  if (refresh.running || (refresh.seq > 0 && now < spinUntil))
    return {
      phase: 'refreshing',
      offset: PULL.rest,
      progress: 1,
      label: 'Refreshing…',
      announce: 'Refreshing',
      tone: 'neutral',
      nextChangeAt: refresh.running ? null : spinUntil,
    };
  const doneUntil = Math.max(refresh.finishedAt, spinUntil) + PULL.doneMs;
  if (refresh.seq > 0 && now < doneUntil) {
    const result = refreshResultLabel(refresh.outcome);
    return {
      phase: 'done',
      offset: PULL.rest,
      progress: 1,
      label: result.label,
      announce: result.label,
      tone: result.tone,
      nextChangeAt: doneUntil,
    };
  }
  return {
    phase: 'hidden',
    offset: 0,
    progress: 0,
    label: '',
    announce: '',
    tone: 'neutral',
    nextChangeAt: null,
  };
}

// Where a pull must not start. The sub-nav strip scrolls sideways; charts scrub
// with a drag; the widget handle drags cards; fields select text.
export const pullBlockedSelector = [
  '.app-subnav',
  '.recharts-wrapper',
  '.pulse-chart-frame',
  '.contribution-chart',
  '.widget-drag-handle',
  'input',
  'textarea',
  'select',
  '[contenteditable="true"]',
  '[data-no-pull-refresh]',
].join(', ');
// Anything layered over the page. Base UI dialogs, sheets and menus are portalled
// outside the scroll root, but an open one still means the page is not the target.
export const pullOverlaySelector = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="listbox"]',
  '[role="menu"]',
  'dialog[open]',
  '.bloom-status[open]',
].join(', ');

/** Browser only: is a dialog, sheet, menu or the status panel showing? */
export const pullOverlayOpen = (document: Document) =>
  [...document.querySelectorAll(pullOverlaySelector)].some(
    (element) => element.getClientRects().length > 0,
  );

/** Browser only: should a touch on this target leave the page alone? */
export function pullBlocked(
  target: EventTarget | null,
  root: Element,
): boolean {
  const document = root.ownerDocument;
  const view = document.defaultView;
  if (pullOverlayOpen(document)) return true;
  let element = target instanceof Element ? target : null;
  if (!element || !root.contains(element)) return true;
  if (element.closest(pullBlockedSelector)) return true;
  // Any strip that scrolls sideways (tables, chip rows) between the finger and the page.
  for (; element && element !== root; element = element.parentElement) {
    if (element.scrollWidth <= element.clientWidth + 1) continue;
    const overflow = view?.getComputedStyle(element).overflowX;
    if (overflow === 'auto' || overflow === 'scroll') return true;
  }
  return false;
}
