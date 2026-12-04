/**
 * "Pause on battery" (Guardian, native/guardian_pause.py): the `batteryPause` part of
 * GET /api/optimizer/control. Absent from builds without Guardian, where the card hides.
 */
export type BatteryPauseState =
  | 'off'
  | 'ready'
  | 'waiting'
  | 'pausing'
  | 'paused'
  | 'resuming';

export type BatteryPauseLast = {
  at: number;
  /** 'pause' (it could not be made), 'ended' (someone else ended it), 'resumed'. */
  what: string;
  ok: boolean;
  detail: string;
};

export type BatteryPauseView = {
  enabled: boolean;
  state: BatteryPauseState;
  /** Who wants the pause that stands: the battery rule or the owner's Pause now. */
  by: 'battery' | 'user' | null;
  /** How the pause that stands was made: a hold (Darkbloom stays connected) or a stop. */
  how: 'hold' | 'stop' | null;
  /** How a pause would be made now (null: Darkbloom isn't running). */
  method: 'hold' | 'stop' | null;
  power: 'battery' | 'ac' | null;
  since: number | null;
  /** When a timed Pause now resumes by itself. */
  until: number | null;
  detail: string;
  blocker: string | null;
  failure: string | null;
  last: BatteryPauseLast | null;
  canPause: boolean;
  canResume: boolean;
  /** On battery with the switch on and nothing paused yet: "Keep serving this time". */
  canKeepServing: boolean;
  servingOnBattery: boolean;
  /** The Shortcuts folder on this Mac, or null. */
  folder: string | null;
  lastRequestId: string | null;
  at: number;
};

const STATES: readonly string[] = [
  'off',
  'ready',
  'waiting',
  'pausing',
  'paused',
  'resuming',
];

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
const text = (value: unknown, limit = 600): value is string =>
  typeof value === 'string' && value.length <= limit;
const optionalText = (value: unknown, limit = 600) =>
  value === null || text(value, limit);
const oneOf = (value: unknown, allowed: readonly (string | null)[]) =>
  allowed.includes(value as string | null);
const optionalTime = (value: unknown) =>
  value === null || (typeof value === 'number' && Number.isFinite(value));

/** The view from a control status (or null: no Guardian, or a reply that doesn't fit). */
export function readBatteryPause(status: unknown): BatteryPauseView | null {
  const v = record(status) ? status.batteryPause : null;
  if (!record(v)) return null;
  const last = v.last;
  const ok =
    typeof v.enabled === 'boolean' &&
    typeof v.state === 'string' &&
    STATES.includes(v.state) &&
    oneOf(v.by, ['battery', 'user', null]) &&
    oneOf(v.how, ['hold', 'stop', null]) &&
    oneOf(v.method, ['hold', 'stop', null]) &&
    oneOf(v.power, ['battery', 'ac', null]) &&
    optionalTime(v.since) &&
    optionalTime(v.until) &&
    text(v.detail) &&
    !!v.detail &&
    optionalText(v.blocker) &&
    optionalText(v.failure) &&
    (last === null ||
      (record(last) &&
        Number.isFinite(last.at) &&
        text(last.what, 40) &&
        typeof last.ok === 'boolean' &&
        text(last.detail, 1000))) &&
    typeof v.canPause === 'boolean' &&
    typeof v.canResume === 'boolean' &&
    typeof v.canKeepServing === 'boolean' &&
    typeof v.servingOnBattery === 'boolean' &&
    optionalText(v.folder, 1024) &&
    optionalText(v.lastRequestId, 64) &&
    Number.isFinite(v.at);
  return ok ? (v as BatteryPauseView) : null;
}

/** The row's one short line; the rest is behind its ⓘ. */
export const BATTERY_LINE = 'Stops serving on battery, serves again on power.';

const HOLD_EXPLAIN =
  'After a minute on battery, BloomGauge asks Darkbloom to pause. Darkbloom stays connected, finishes the work it accepted, unloads its model and takes no new work. Ten seconds after you plug in it serves again, and the model loads again within a few minutes.';
const STOP_EXPLAIN =
  'After two minutes on battery, BloomGauge stops Darkbloom. Ten seconds after you plug in it starts it again, and the first paid job comes about two minutes after that. This version of Darkbloom has no lighter pause. BloomGauge has to be open to start it again, so keep Open at Login on.';
const UNKNOWN_EXPLAIN =
  'After a minute or two on battery, BloomGauge pauses Darkbloom, and ten seconds after you plug in it serves again. How it pauses depends on your Darkbloom version, which shows here once Darkbloom runs.';
const BOTH_EXPLAIN =
  'Pause now and Resume now do the same by hand. Resume now on battery serves until the Mac goes to power or back to battery.';

/** The shorthand a Shortcut can use: files in a folder BloomGauge reads. */
export const shortcutsText = (folder: string | null): string =>
  folder
    ? `Shortcuts: save a text file named pause (a number inside is the minutes) or resume in ${folder}. BloomGauge reads it within seconds and deletes it. status.txt there says paused, resuming, serving or not running.`
    : '';

/** Behind the ⓘ: the rule for the way this Darkbloom pauses, then Pause now, then Shortcuts. */
export function batteryPauseExplain(view: BatteryPauseView): string {
  const how =
    (view.how ?? view.method) === 'hold'
      ? HOLD_EXPLAIN
      : (view.how ?? view.method) === 'stop'
        ? STOP_EXPLAIN
        : UNKNOWN_EXPLAIN;
  return [how, BOTH_EXPLAIN, shortcutsText(view.folder)]
    .filter(Boolean)
    .join(' ');
}

/** The status line under the row, or null when it would only restate the switch ("On", "Off").
 * It shows while a pause is made, stands or ends, on battery before the pause, and while the
 * Mac serves on battery because you said so. */
export function batteryPauseStatus(view: BatteryPauseView): string | null {
  if (view.state === 'off') return null;
  if (
    view.state === 'ready' &&
    !view.servingOnBattery &&
    view.power !== 'battery'
  )
    return null;
  return view.detail;
}

/** A second line: what failed on the way to a pause, or how the last one ended when it went
 * wrong (a pause that could not be made). Null when there is nothing to add to the status
 * line, which already says why a pause cannot start (the view's detail names the blocker). */
export function batteryPauseNote(view: BatteryPauseView): string | null {
  if (view.state === 'pausing' && view.failure) return view.failure;
  if (view.state === 'ready' && view.last && !view.last.ok)
    return view.last.detail;
  return null;
}

/** Poll faster while a pause is made or ended. */
export const batteryPauseBusy = (view: BatteryPauseView | null) =>
  view?.state === 'pausing' || view?.state === 'resuming';

/** Pause now: how long. `null` is until the owner resumes (a day at most). */
export const PAUSE_CHOICES: readonly {
  minutes: number | null;
  label: string;
}[] = [
  { minutes: null, label: 'Until I resume' },
  { minutes: 30, label: '30 minutes' },
  { minutes: 60, label: '1 hour' },
  { minutes: 120, label: '2 hours' },
  { minutes: 240, label: '4 hours' },
  { minutes: 480, label: '8 hours' },
];

export type BatteryPauseRequest =
  | { action: 'battery-pause'; requestId: string; enabled: boolean }
  | {
      action: 'battery-pause';
      requestId: string;
      command: 'pause';
      minutes?: number;
    }
  | { action: 'battery-pause'; requestId: string; command: 'resume' };

export const batterySwitchRequest = (
  enabled: boolean,
  requestId: string,
): BatteryPauseRequest => ({ action: 'battery-pause', requestId, enabled });

export const pauseNowRequest = (
  minutes: number | null,
  requestId: string,
): BatteryPauseRequest =>
  minutes === null
    ? { action: 'battery-pause', requestId, command: 'pause' }
    : { action: 'battery-pause', requestId, command: 'pause', minutes };

export const resumeNowRequest = (requestId: string): BatteryPauseRequest => ({
  action: 'battery-pause',
  requestId,
  command: 'resume',
});
