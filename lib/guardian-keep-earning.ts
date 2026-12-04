/**
 * "Keep this Mac earning" (Guardian, native/guardian_modes.py): the `keepEarning` part of
 * GET /api/optimizer/control. Absent from builds without Guardian, where the card hides.
 */
export type KeepEarningScope =
  | 'manager'
  | 'manual'
  | 'schedule'
  | 'autopilot'
  | 'stopped';

export type KeepEarningPause = 'battery' | 'user' | 'addon';

export type KeepEarningView = {
  enabled: boolean;
  scope: KeepEarningScope;
  owner: string | null;
  selection: string | null;
  autopilot: boolean;
  /** Darkbloom 0.9.15 Autopilot's phase, or null/absent (not enrolled, an older app). */
  autopilotPhase?: string | null;
  /** The 'stopped' scope of a pause on purpose (native/guardian_pause.py): the battery rule,
   * your Pause now, or a Darkbloom add-on. null or absent: not paused (your own Stop, the
   * availability schedule, an older app). */
  paused?: KeepEarningPause | null;
  keepWarm: boolean;
  label: string;
  explain: string;
  detail: string;
  attention: string | null;
  last: { at: number; action: string; detail: string } | null;
  /** Darkbloom holds fewer of the selected models than there are, so they take turns
   * (native/model_slots.py rotation); null or absent: no rotation, or an older app. */
  rotation?: { slots: number; selected: number } | null;
  canChange: boolean;
  lastRequestId: string | null;
  at: number;
};

const SCOPES: readonly string[] = [
  'manager',
  'manual',
  'schedule',
  'autopilot',
  'stopped',
];

const PAUSES: readonly (KeepEarningPause | null)[] = [
  'battery',
  'user',
  'addon',
  null,
];

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
const text = (value: unknown, limit = 600): value is string =>
  typeof value === 'string' && value.length <= limit;
const optionalText = (value: unknown, limit = 600) =>
  value === null || text(value, limit);
const count = (value: unknown): value is number =>
  typeof value === 'number' &&
  Number.isInteger(value) &&
  value >= 0 &&
  value <= 64;
const validRotation = (value: unknown) =>
  value === undefined ||
  value === null ||
  (record(value) &&
    count(value.slots) &&
    count(value.selected) &&
    value.slots < value.selected);

/** The view from a control status (or null: no Guardian, or a reply that doesn't fit). */
export function readKeepEarning(status: unknown): KeepEarningView | null {
  const v = record(status) ? status.keepEarning : null;
  if (!record(v)) return null;
  const last = v.last;
  const ok =
    typeof v.enabled === 'boolean' &&
    typeof v.scope === 'string' &&
    SCOPES.includes(v.scope) &&
    optionalText(v.owner, 40) &&
    optionalText(v.selection, 300) &&
    typeof v.autopilot === 'boolean' &&
    (v.autopilotPhase === undefined || optionalText(v.autopilotPhase, 20)) &&
    (v.paused === undefined ||
      PAUSES.includes(v.paused as KeepEarningPause | null)) &&
    typeof v.keepWarm === 'boolean' &&
    text(v.label, 80) &&
    !!v.label &&
    text(v.explain) &&
    text(v.detail) &&
    !!v.detail &&
    optionalText(v.attention) &&
    (last === null ||
      (record(last) &&
        Number.isFinite(last.at) &&
        text(last.action, 40) &&
        text(last.detail, 1000))) &&
    validRotation(v.rotation) &&
    typeof v.canChange === 'boolean' &&
    optionalText(v.lastRequestId, 64) &&
    Number.isFinite(v.at);
  return ok ? (v as KeepEarningView) : null;
}

/** The small status in front of the detail line. */
export function keepEarningSummary(view: KeepEarningView): string {
  // A pause on purpose is not an off switch: the pause ends by itself (or with Resume now),
  // and then this setting keeps the model running again.
  if (view.scope === 'stopped' && view.paused) return 'On hold';
  if (view.scope === 'stopped') return 'Darkbloom is off';
  if (view.scope === 'autopilot') {
    // Darkbloom 0.9.15: shadow and waiting change no models; transitioning and recovering are
    // changing them (guardian_modes.AUTOPILOT_POLICY).
    if (view.autopilotPhase === 'shadow') return 'Autopilot (shadow)';
    if (view.autopilotPhase === 'waiting') return 'Autopilot (waiting)';
    if (view.autopilotPhase === 'paused') return 'Autopilot paused';
    if (view.autopilotPhase === 'transitioning' || view.autopilotPhase === 'recovering')
      return 'Autopilot switching';
    // Only an active Autopilot chooses; an unknown phase is just "on".
    if (view.autopilotPhase === 'active') return 'Autopilot manages';
    return 'Autopilot on';
  }
  // The detail says what the Manager does; this only says it's on.
  if (view.scope === 'manager') return 'Manager on';
  if (!view.enabled) return 'Off';
  return view.attention ? 'Working on it' : 'On';
}

/** Under the Manager the explanation must hold too: the Manager itself switches models, so
 * "never changes your model choice" is true only while it is off. It is shown while the
 * Manager is on, so it says what happens now first (UI review, Oct 6: "When the Manager is
 * off…" read wrong with the Manager on). */
export const MANAGER_EXPLAIN =
  'While the Manager is on, the Manager keeps its model running. With the Manager off, BloomGauge restarts or reloads the model you chose if Darkbloom stops serving it.';

/** The full explanation (behind the ⓘ under the Manager). */
export const keepEarningExplain = (view: KeepEarningView): string =>
  view.scope === 'manager' ? MANAGER_EXPLAIN : view.explain;

/** 58 copy cut: the short line under the Manager; the rest is behind the ⓘ. */
export const MANAGER_LINE = 'The Manager keeps its model running.';
/** Pass 2: the one short line with the Manager off (the setting's whole rule, view.explain, is
 * behind the ⓘ in every mode). */
export const KEEP_LINE = 'Reloads your model if Darkbloom stops serving it.';

/** The line under the switch's title. */
export const keepEarningLine = (view: KeepEarningView): string =>
  view.scope === 'manager' ? MANAGER_LINE : KEEP_LINE;

/** Under "On hold", for a pause of BloomGauge's own (the Pause on battery row has the rest). */
export const PAUSE_WAIT = 'Takes over again when the pause ends.';

/** The status line under the row, or null when it would only restate the switch ("On",
 * "Manager on"): shown while it works on something, and when Darkbloom is off or Autopilot
 * decides (pass 2: no status line that just restates On). */
export function keepEarningStatus(view: KeepEarningView): string | null {
  if (!view.attention && ['manual', 'schedule', 'manager'].includes(view.scope))
    return null;
  // The Pause on battery row says when and how it paused; this row only says it waits. A
  // Darkbloom add-on's hold keeps its own sentence: it names the add-on.
  if (
    view.scope === 'stopped' &&
    (view.paused === 'battery' || view.paused === 'user')
  )
    return `${keepEarningSummary(view)} · ${PAUSE_WAIT}`;
  return `${keepEarningSummary(view)} · ${view.detail}`;
}

/** The reply didn't come back (a timeout or a dropped connection): the card reads the state again. */
export const INTERRUPTED = 'Interrupted · checking…';

/** Asked before the switch goes off: turning it off quietly stops every recovery. */
export const TURN_OFF_QUESTION =
  'Turn off Keep this Mac earning? BloomGauge then stops reloading or restarting your model when Darkbloom stops serving it, until you turn this on again.';

/** The last action without the card's own title in front of it. */
export function lastDetail(view: KeepEarningView): string | null {
  if (!view.last) return null;
  const prefix = `${view.label} · `;
  const text = view.last.detail.startsWith(prefix)
    ? view.last.detail.slice(prefix.length)
    : view.last.detail;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** 'Yesterday' for an action on an earlier day (the card keeps a day of them), else ''. */
export function dayWord(at: number, now: number): string {
  return new Date(at * 1000).toDateString() ===
    new Date(now * 1000).toDateString()
    ? ''
    : 'Yesterday';
}

export type KeepEarningRequest = {
  action: 'keep-earning';
  requestId: string;
  enabled: boolean;
};

export const keepEarningRequest = (
  enabled: boolean,
  requestId: string,
): KeepEarningRequest => ({ action: 'keep-earning', requestId, enabled });
