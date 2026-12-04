// Optimizer → Model controls → Models held at once (native/model_slots.py, GET/POST
// /api/model-slots): Darkbloom's `[backend] max_model_slots`, changed after a confirmation, then a
// plain Darkbloom restart. On the Mac and the owner's phone. Offered with three or more selected
// models (2 to that number), or two held one at a time; with Darkbloom Autopilot on, the number
// is only shown, with "Reset to 3" below 3. The Keep this Mac earning card and Why not earning?
// name a rotation (rotationText) and point here.

export const MODEL_SLOTS_PATH = '/api/model-slots';
export const MODEL_SLOTS_ACTION = 'model-slots';

export const SLOTS_TITLE = 'Models held at once';
/** The honest note under the setting: BK Strategy Lab's words (Oct 2). */
export const SLOTS_NOTE =
  'Holding more models at once usually lowers pay. In recent public data (week to Oct 20), Macs holding two models earned about two thirds as much per hour as Macs running one, and about half as much when Gemma was the main model (BloomGauge’s network data; an independent Eigen Labs test agrees for Gemma). Holding fewer means more swaps, and each swap costs a few minutes of warm-up before the new model earns.';
/** The confirmation while Darkbloom runs (native/model_slots.py: it waits for a request in
 * progress, then `darkbloom restart` drains: accepted requests finish, never --force). */
export const RESTART_TEXT =
  'Darkbloom restarts to apply this. Requests in progress finish first.';
export const STOPPED_TEXT =
  'Darkbloom is stopped, so nothing restarts. It applies on the next start.';
/** Under Autopilot the number is only shown (Autopilot is shadow-only: no claim that it
 * plans or picks models; Oct 8). */
export const AUTOPILOT_TEXT = 'Darkbloom Autopilot is on.';
/** Autopilot's reset (Darkbloom's default). */
export const RESET_SLOTS = 3;
export const RESET_LABEL = `Reset to ${RESET_SLOTS}`;
/** Where the setting is, for the lines that point to it. */
export const SLOTS_PLACE = 'Model controls → Models held at once';

export type SlotsStatus =
  | 'working'
  | 'waiting'
  | 'done'
  | 'failed'
  | 'unconfirmed'
  | 'cancelled';
export type SlotsResult = {
  id: string;
  /** 'set': a new number; 'restart': applying a number already saved. */
  kind: 'set' | 'restart';
  slots: number;
  restart: boolean;
  status: SlotsStatus;
  detail: string;
  at: number;
};
export type ModelSlotsView = {
  /** Shown here (mode set). */
  available: boolean;
  /** 'choose': pick 2 up to the number selected; 'autopilot': shown, only "Reset to 3". */
  mode: 'choose' | 'autopilot' | null;
  /** Why it isn't shown. */
  reason:
    | 'setup'
    | 'unreadable'
    | 'autopilot'
    | 'one-model'
    | 'all-loaded'
    | 'unavailable'
    | null;
  /** max_model_slots in Darkbloom's settings (3, Darkbloom's default, when not set). */
  current: number | null;
  configured: boolean;
  /** How many models are selected in Darkbloom. */
  selected: number;
  /** The smallest choice: 2 (one slot with two models swaps on every request). */
  min: number;
  /** The largest choice (the number selected, at most 32). */
  max: number;
  /** How many of them fit in this Mac's memory together, or null when a size is unknown. */
  fit: number | null;
  suggested: number | null;
  /** Autopilot: the number is below 3, so "Reset to 3" is offered. */
  canReset: boolean;
  /** A number BloomGauge saved isn't applied yet (its restart was refused or failed). */
  restartNeeded: boolean;
  darkbloom: 'running' | 'stopped' | 'unknown';
  /** Why it can't be changed right now, in plain words. */
  blocker: string | null;
  result: SlotsResult | null;
  /** The change is still waiting, so Cancel stops it. */
  canCancel: boolean;
  lastRequestId: string | null;
  remote: boolean;
  at: number;
};
export type SlotsRequest =
  | {
      action: 'set';
      requestId: string;
      slots: number;
      expectedSlots: number;
      restart: boolean;
    }
  | { action: 'restart'; requestId: string; expectedSlots: number }
  | { action: 'cancel'; requestId: string };

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const whole = (v: unknown, min = 0, max = 64): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= min && v <= max;
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown, limit: number): v is string =>
  typeof v === 'string' && v.length <= limit;
const REASONS: readonly unknown[] = [
  null,
  'setup',
  'unreadable',
  'autopilot',
  'one-model',
  'all-loaded',
  'unavailable',
];
const MODES: readonly unknown[] = [null, 'choose', 'autopilot'];
const STATES: readonly unknown[] = ['running', 'stopped', 'unknown'];
const STATUSES: readonly unknown[] = [
  'working',
  'waiting',
  'done',
  'failed',
  'unconfirmed',
  'cancelled',
];

function validResult(v: unknown): v is SlotsResult {
  return (
    record(v) &&
    text(v.id, 64) &&
    (v.kind === 'set' || v.kind === 'restart') &&
    whole(v.slots, 0, 1024) &&
    typeof v.restart === 'boolean' &&
    STATUSES.includes(v.status) &&
    text(v.detail, 400) &&
    finite(v.at)
  );
}

/** The view from GET/POST /api/model-slots, or null when the reply doesn't fit. */
export function readModelSlots(value: unknown): ModelSlotsView | null {
  if (!record(value)) return null;
  const v = value;
  const ok =
    typeof v.available === 'boolean' &&
    MODES.includes(v.mode) &&
    REASONS.includes(v.reason) &&
    (v.current === null || whole(v.current, 0, 1024)) &&
    typeof v.configured === 'boolean' &&
    whole(v.selected) &&
    v.min === 2 &&
    whole(v.max, 0, 32) &&
    (v.fit === null || whole(v.fit)) &&
    (v.suggested === null || whole(v.suggested, 2, 32)) &&
    typeof v.canReset === 'boolean' &&
    typeof v.restartNeeded === 'boolean' &&
    STATES.includes(v.darkbloom) &&
    (v.blocker === null || text(v.blocker, 400)) &&
    (v.result === null || validResult(v.result)) &&
    typeof v.canCancel === 'boolean' &&
    (v.lastRequestId === null || text(v.lastRequestId, 64)) &&
    typeof v.remote === 'boolean' &&
    finite(v.at);
  if (!ok) return null;
  const view = value as ModelSlotsView;
  // Shown means a mode and a number; choosing needs a range and a suggestion.
  if (view.available !== (view.mode !== null)) return null;
  if (view.available && view.current === null) return null;
  if (
    view.mode === 'choose' &&
    (view.suggested === null || view.max < view.min)
  )
    return null;
  return view;
}

/** A change is being applied (the setting stays on screen while it is). */
export function slotsBusy(view: ModelSlotsView | null): boolean {
  return !!view?.result && ['working', 'waiting'].includes(view.result.status);
}

export function showSlots(view: ModelSlotsView | null): boolean {
  return !!view && (view.available || slotsBusy(view));
}

/** 2 up to the number selected. */
export function slotsChoices(view: ModelSlotsView): number[] {
  const out: number[] = [];
  for (let n = view.min; n <= view.max; n++) out.push(n);
  return out;
}

/** What the choice starts at: the suggestion, else the current number, within the range. */
export function initialChoice(view: ModelSlotsView): number {
  const start = view.suggested ?? view.current ?? view.min;
  return Math.min(Math.max(view.min, start), Math.max(view.min, view.max));
}

const models = (n: number) => `${n} model${n === 1 ? '' : 's'}`;

/** What Darkbloom does now with the models you selected. */
export function slotsSummary(view: ModelSlotsView): string {
  const n = view.selected,
    current = view.current ?? 3;
  if (current >= n)
    return `${n === 2 ? 'Both' : `All ${n}`} of your models stay loaded.`;
  return `Up to ${current} of your ${models(n)} loaded; the others swap in.`;
}

/** The suggestion and why. */
export function suggestionText(view: ModelSlotsView): string {
  const s = view.suggested;
  if (s === null) return '';
  if (view.fit === null) return `Suggested: ${s} · some sizes unknown`;
  if (view.fit >= view.selected)
    return `Suggested: ${s} · ${view.selected === 2 ? 'both' : `all ${view.selected}`} fit in memory`;
  if (view.fit < view.min)
    return `Suggested: ${s} · too big together for memory`;
  return `Suggested: ${s} · ${view.fit} of ${view.selected} fit in memory`;
}

/** Darkbloom holds `slots` of the `selected` models at a time: they take turns. Shared with the
 * Keep this Mac earning card and Why not earning?. */
export function rotationText(slots: number, selected: number): string {
  return `${slots} of your ${selected} models stay loaded at a time, so they take turns; each swap costs a few minutes of warm-up.`;
}

/** Warnings for the number chosen: below the number selected (they take turns), above what
 * fits in memory (Darkbloom may not be able to load the next one). */
export function choiceWarnings(view: ModelSlotsView, slots: number): string[] {
  const out: string[] = [];
  if (slots < view.selected) out.push(rotationText(slots, view.selected));
  if (view.fit !== null && slots > view.fit)
    out.push(
      view.fit < view.min
        ? 'Together they need more memory than this Mac has: the next one may not load.'
        : `Only ${view.fit} fit in memory together: with ${slots}, the next one may not load.`,
    );
  return out;
}

/** Under Autopilot: the number, and that Autopilot plans within it. */
export function autopilotText(view: ModelSlotsView): string {
  return `Darkbloom holds up to ${models(view.current ?? 3)} at once. ${AUTOPILOT_TEXT}`;
}

/** A number saved but not applied yet. */
export function restartNeededText(view: ModelSlotsView): string {
  return `Saved: up to ${models(view.current ?? 3)} at once · applies after a restart.`;
}

export function confirmTitle(slots: number): string {
  return `Hold up to ${models(slots)} at once?`;
}

export const RESET_TITLE = `Reset to ${RESET_SLOTS} models at once?`;
export const RESTART_TITLE = 'Restart Darkbloom now?';

export function confirmText(view: ModelSlotsView): string {
  return view.darkbloom === 'running' ? RESTART_TEXT : STOPPED_TEXT;
}

export function confirmLabel(view: ModelSlotsView): string {
  return view.darkbloom === 'running' ? 'Restart Darkbloom' : 'Save';
}

/** Why the chosen number can't be sent now, or '' (the button is off then too when the number
 * is the current one and only a Restart is needed). */
export function choiceBlocker(view: ModelSlotsView, slots: number): string {
  if (slotsBusy(view)) return '';
  if (view.blocker) return view.blocker;
  if (slots === view.current && !view.restartNeeded)
    return `Darkbloom holds up to ${models(slots)} at once now.`;
  return '';
}

/** POST body for the number chosen: the number seen (expectedSlots) and whether Darkbloom was
 * running (the confirmation read), so a change made meanwhile is refused. */
export function slotsRequest(
  view: ModelSlotsView,
  slots: number,
  requestId: string,
): SlotsRequest {
  return {
    action: 'set',
    requestId,
    slots,
    expectedSlots: view.current ?? 3,
    restart: view.darkbloom === 'running',
  };
}

/** Restart Darkbloom so it uses the number already saved. */
export function restartRequest(
  view: ModelSlotsView,
  requestId: string,
): SlotsRequest {
  return { action: 'restart', requestId, expectedSlots: view.current ?? 3 };
}

/** Cancel the change while it waits. */
export function cancelRequest(requestId: string): SlotsRequest {
  return { action: 'cancel', requestId };
}
