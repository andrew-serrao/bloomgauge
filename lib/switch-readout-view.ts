// What the switch readout's card and strip say (1.61 G1): the header and strip words, when the
// card is one line, which lights show what under them, and the order the lights fill in.
// Everything here is a pure function of the payload (lib/switch-readout.ts) and "now" on the
// Mac's clock (macNow), so native/switch_readout_golden.json pins every word in
// lib/switch-readout-view.test.mjs; the components only draw. Nothing is invented: a missing
// number or model is left out of the line, never printed as 0, NaN or a guess.
import { IDLE_WORD } from './glossary';
import { modelLabel } from './model-label';
import {
  clockText,
  focusLight,
  isSteady,
  kindChip,
  LIGHT_IDS,
  lightName,
  mmss,
  modelPill,
  ROW_CATALOG,
  stateWord,
  type LightId,
  type LightState,
  type ReadoutKind,
  type ReadoutRow,
  type ReadoutStage,
  type ReadoutTone,
  type RowState,
  type SwitchReadout,
} from './switch-readout';

/** The card is one line this long after a success, and after the first readings of a
 * ready model (spec section 3: "compact after 60 s"). The approved mock uses 14 s so the
 * collapse can be watched. */
export const COLLAPSE_AFTER_SECONDS = 60;
/** The Overview strip stays this long after a success, then goes (a short moment: the
 * golden file shows it 13 s after the switch and not 18 s after). */
export const STRIP_LINGER_SECONDS = 15;
/** Lights that turn green between two polls play left to right this far apart (spec
 * section 5), at most this far from the first one. */
export const QUEUE_STEP_MS = 300;
export const QUEUE_CAP_MS = 1500;

type Names = (modelId: string) => string;
export type ReadoutTextOptions = {
  /** Display name of a model id (the app's one name per model). */
  name?: Names;
  /** Tests only: the time zone the clock words are written in; the app leaves it. */
  timeZone?: string;
};

const named = (id: string | null, name: Names) => (id ? name(id) : '');
const stateOf = (r: SwitchReadout, id: LightId) =>
  r.stages.find((s) => s.id === id)?.state;
/** The Load light is red: the model is not in memory (the pill says "Not loaded"). */
export const loadFailed = (r: SwitchReadout) => stateOf(r, 'load') === 'bad';

/** The card's title: it names the model, not the process. */
export function readoutTitle(
  r: SwitchReadout,
  { name = modelLabel }: ReadoutTextOptions = {},
) {
  const from = named(r.from, name);
  const to = named(r.to, name);
  switch (r.kind) {
    case 'switching':
      return from && to
        ? `${from} → ${to}`
        : to
          ? `Switching to ${to}`
          : 'Switching model';
    case 'restoring':
      return to ? `Going back to ${to}` : 'Going back';
    case 'held':
      return 'Not switching yet';
    case 'failed':
      return loadFailed(r)
        ? to
          ? `${to} did not load`
          : 'The model did not load'
        : to
          ? `${to} is not ready`
          : 'The model is not ready';
    case 'done':
      return to ? `${to} is ready` : 'The model is ready';
    case 'restored':
      return to ? `Back on ${to}` : 'Back on the earlier model';
    case 'ready':
      return to ? `${to} is serving` : 'The model is serving';
    case 'notready':
      return to
        ? `${to} is ${loadFailed(r) ? 'not loaded' : 'not ready'}`
        : `The model is ${loadFailed(r) ? 'not loaded' : 'not ready'}`;
    default:
      return to || 'Your model';
  }
}

/** Why a switch started ("You picked it in Manual"). The Manager gives its own reason
 * (byText); without one the Manager's log entry written at the start says it ("Manager
 * returns home"), else just "Manager". */
function startedBy(r: SwitchReadout) {
  if (r.by === 'you') return 'You picked it in Manual';
  if (r.by === 'manager') {
    if (r.byText) return `Manager: ${r.byText}`;
    const start = r.startedAt;
    const entry =
      start == null
        ? undefined
        : r.log.find(
            (e) => Math.abs(e.at - start) < 0.5 && /^Manager\b/.test(e.title),
          );
    return entry ? entry.title : 'Manager';
  }
  if (r.by === 'optimizer') return r.byText ? `Rule: ${r.byText}` : 'Rule';
  if (r.by === 'bloomgauge') return r.byText ?? '';
  return '';
}

/** "47.9 s" for a switch time; '' when there is none. */
export const switchTimeText = (r: SwitchReadout) =>
  r.downtimeSeconds == null ? '' : `${r.downtimeSeconds.toFixed(1)} s`;

export type ReadoutHeader = {
  chip: string;
  tone: ReadoutTone;
  title: string;
  /** The line under the title: who started it and when, what keeps serving, since when. */
  sub: string;
  /** The big number on the right: elapsed, countdown or switch time. '' when there is none. */
  timer: string;
  /** The words under it ("of about 0:50", "next try 6:04 PM"); '' when there is no timer. */
  timerCaption: string;
};

/** The card's header at `now` (the Mac's clock, seconds). */
export function readoutHeader(
  r: SwitchReadout,
  now: number,
  options: ReadoutTextOptions = {},
): ReadoutHeader {
  const { name = modelLabel, timeZone } = options;
  const clock = (t: number, seconds = false) => clockText(t, seconds, timeZone);
  const { chip, tone } = kindChip(r.kind);
  const title = readoutTitle(r, options);
  const startedAt = r.startedAt;
  let sub = '';
  let timer = '';
  let timerCaption = '';
  switch (r.kind) {
    case 'switching':
    case 'done':
    case 'failed': {
      sub = [
        startedBy(r),
        startedAt == null ? '' : clock(startedAt, true),
        r.notEarningSince == null
          ? ''
          : `not earning since ${clock(r.notEarningSince)}`,
      ]
        .filter(Boolean)
        .join(' · ');
      break;
    }
    case 'restoring':
    case 'restored': {
      // The pick that did not load; `from` is that pick while going back.
      const abandoned = named(r.prior?.model ?? r.from, name);
      sub = [
        abandoned ? `${abandoned} did not load` : '',
        startedAt == null ? '' : clock(startedAt, true),
      ]
        .filter(Boolean)
        .join(' · ');
      break;
    }
    case 'held':
      sub = r.from ? `${named(r.from, name)} keeps serving` : '';
      break;
    case 'ready':
      sub = r.readySince == null ? '' : `Serving since ${clock(r.readySince)}`;
      break;
    case 'notready':
      sub = r.lastReadyAt == null ? '' : `Last ready ${clock(r.lastReadyAt)}`;
      break;
    default:
      sub = 'Waiting for fresh readings';
  }
  switch (r.kind) {
    case 'switching':
    case 'restoring':
      if (startedAt != null) {
        timer = mmss(now - startedAt);
        if (r.estimateSeconds != null) {
          timerCaption = `of about ${mmss(r.estimateSeconds)}`;
        }
      }
      break;
    case 'held':
      // A next try that is due shows no 0:00 countdown (Nov 4: frozen at "0:00, next try").
      if (r.nextTryAt != null && r.nextTryAt > now) {
        timer = mmss(r.nextTryAt - now);
        timerCaption = `next try ${clock(r.nextTryAt)}`;
      }
      break;
    case 'failed':
      if (startedAt != null && r.endedAt != null) {
        timer = mmss(r.endedAt - startedAt);
        timerCaption = 'when it stopped';
      }
      break;
    case 'done':
    case 'restored':
      timer = switchTimeText(r);
      if (timer) timerCaption = 'switch time';
      break;
    case 'notready':
      if (r.lastReadyAt != null) {
        timer = mmss(now - r.lastReadyAt);
        timerCaption = 'not earning';
      }
      break;
    default:
  }
  return { chip, tone, title, sub, timer, timerCaption };
}

/** One full card or one line. A success (or the first readings of a ready model) shows the
 * full card for COLLAPSE_AFTER_SECONDS, then one line; the person can open it again. All
 * the other kinds are always the full card. An unknown success time reads as long ago:
 * nothing is celebrated that cannot be dated. */
export function cardMode(r: SwitchReadout, now: number): 'full' | 'compact' {
  const since =
    r.kind === 'ready'
      ? r.readySince
      : r.kind === 'done' || r.kind === 'restored'
        ? r.endedAt
        : undefined;
  if (since === undefined) return 'full';
  return since !== null && now - since < COLLAPSE_AFTER_SECONDS
    ? 'full'
    : 'compact';
}

/** Whether the words on the card or strip change with the clock alone, so the screen should
 * tick once a second: running switches, a countdown, the not-earning timer, and a success
 * until it collapses. */
export function isTicking(r: SwitchReadout, now: number) {
  if (
    r.kind === 'switching' ||
    r.kind === 'restoring' ||
    r.kind === 'held' ||
    r.kind === 'notready'
  ) {
    return true;
  }
  return (
    r.kind !== 'failed' && r.kind !== 'checking' && cardMode(r, now) === 'full'
  );
}

export type ReadoutStrip = {
  tone: ReadoutTone;
  text: string;
  /** "Load · working": the light the card would talk about. */
  sub: string;
  states: LightState[];
};

/** A line that may wrap on a phone: its last " · part" (a time or a duration) stays whole
 * and the dot stays with the word before it, so no lone "s" or "3:06" is left on a line
 * of its own. The words are not changed. */
export function holdTogether(text: string): string {
  const at = text.lastIndexOf(' · ');
  if (at < 0) return text;
  const tail = text.slice(at + 3).replace(/ /g, '\u00A0');
  return `${text.slice(0, at)}\u00A0· ${tail}`;
}

/** The Overview strip: one line while a switch runs, is held, failed, going back or the
 * model is not ready, and for STRIP_LINGER_SECONDS after a success; never for a ready or
 * checking model. null when nothing should show. */
export function readoutStrip(
  r: SwitchReadout,
  now: number,
  options: ReadoutTextOptions = {},
): ReadoutStrip | null {
  const { name = modelLabel } = options;
  const to = named(r.to, name);
  const header = readoutHeader(r, now, options);
  let text: string;
  switch (r.kind) {
    case 'ready':
    case 'checking':
      return null;
    case 'switching':
      text = to ? `Switching to ${to}` : 'Switching model';
      break;
    case 'restoring':
      text = to ? `Going back to ${to}` : 'Going back';
      break;
    case 'held':
      text = to ? `Switch to ${to} is on hold` : 'Switch is on hold';
      break;
    case 'failed':
      text = header.title;
      break;
    case 'done':
    case 'restored': {
      if (r.endedAt == null || now - r.endedAt >= STRIP_LINGER_SECONDS) {
        return null;
      }
      const time = switchTimeText(r);
      text = `${to ? `${to} is ready` : 'The model is ready'}${time ? ` · ${time}` : ''}`;
      break;
    }
    default:
      text = header.timer ? `${header.title} · ${header.timer}` : header.title;
  }
  const focus = focusLight(r);
  return {
    tone: header.tone,
    text,
    sub: `${lightName(focus, r.kind)} · ${stateWord(stateOf(r, focus) ?? 'pending', r.kind)}`,
    states: r.stages.map((s) => s.state),
  };
}

/** The one-word caption under a light in the steady views, and the fallback anywhere an
 * empty circle or a dash would otherwise stand without a word. */
function emptyCaption(stage: ReadoutStage, kind: ReadoutKind) {
  if (stage.state === 'pending') return isSteady(kind) ? 'Not checked' : '';
  if (stage.state === 'na') {
    return isSteady(kind) && stage.id === 'check' ? 'No switch' : 'Not needed';
  }
  return '';
}

export type LightView = {
  id: LightId;
  name: string;
  /** What is drawn (can lag the payload while lights fill in one by one). */
  state: LightState;
  word: string;
  /** A done light with a caveat: a small gold dot. */
  note: boolean;
  /** Phone caption: seconds so far ("7s"), the time it finished ("+12s"), or in the steady
   * views the one-word caption. */
  time: string;
  /** Desktop caption under the light ("+11.6 GB", "Until 6:04 PM", "Not checked"). */
  fact: string;
};

/** The six lights as drawn at `now`. `shown` (optional) is what is drawn right now when it
 * differs from the payload because lights are filling in one at a time: the captions wait
 * until the drawn state is the payload's. */
export function lightViews(
  r: SwitchReadout,
  now: number,
  shown?: readonly LightState[],
): LightView[] {
  const steady = isSteady(r.kind);
  return r.stages.map((stage, i) => {
    const state = shown?.[i] ?? stage.state;
    const settled = state === stage.state;
    const fact = settled ? stage.fact || emptyCaption(stage, r.kind) : '';
    let time = '';
    if (!settled) {
      time = '';
    } else if (steady) {
      time = fact;
    } else if (state === 'active' && stage.since != null) {
      time = `${Math.max(0, Math.floor(now - stage.since))}s`;
    } else if (
      (state === 'ok' || state === 'bad' || state === 'held') &&
      stage.at != null &&
      r.startedAt != null
    ) {
      time = `+${Math.max(0, Math.round(stage.at - r.startedAt))}s`;
    }
    return {
      id: stage.id,
      name: lightName(stage.id, r.kind),
      state,
      word: stateWord(state, r.kind),
      note: stage.note && state === 'ok',
      time,
      fact,
    };
  });
}

/** The accessible name of a light: "Load: working". */
export const lightLabel = (view: Pick<LightView, 'name' | 'word'>) =>
  `${view.name}: ${view.word}`;

export type LightChange = {
  index: number;
  id: LightId;
  state: LightState;
  /** Wait this long before drawing the change (0: at once). */
  delayMs: number;
};

/** The changes to draw to get from what is drawn (`shown`) to the payload's lights, left
 * to right. Each light that turns green takes the next place in a line, QUEUE_STEP_MS
 * after the one before and never more than QUEUE_CAP_MS after the first, so lights that
 * all turned green between two polls play one by one and none is skipped; any other change
 * (working, held, failed, not needed) is drawn once the greens to its left are. */
export function lightQueue(
  shown: readonly LightState[] | null,
  next: readonly LightState[],
): LightChange[] {
  const changes: LightChange[] = [];
  let place = 0;
  next.forEach((state, index) => {
    const before = shown?.[index];
    if (before === state) return;
    changes.push({
      index,
      id: LIGHT_IDS[index],
      state,
      delayMs: Math.min(place * QUEUE_STEP_MS, QUEUE_CAP_MS),
    });
    if (state === 'ok') place++;
  });
  return changes;
}

export type StepView = {
  id: string;
  /** The stall report's number, "Step n of 10" (0 to 10). */
  step: number;
  label: string;
  /** The internal name, shown under "All steps". */
  code: string;
  state: RowState;
  detail: string;
  /** "+4.2 s" into the switch, or the clock time in the steady views; '' for a step
   * nothing has happened to. */
  time: string;
};

const TOUCHED: readonly RowState[] = ['ok', 'warn', 'bad', 'held', 'active'];

function stepText(row: ReadoutRow, kind: ReadoutKind) {
  if (row.detail) return row.detail;
  if (row.state === 'pending') {
    return isSteady(kind) ? 'Not checked yet' : 'Waiting its turn';
  }
  if (row.state === 'na') return 'Not needed right now';
  if (row.state === 'stop') return 'Not reached';
  return '';
}

/** The steps behind one light, or (light null) behind all of them grouped by light. */
export function stepViews(
  r: SwitchReadout,
  light: LightId | null,
  options: ReadoutTextOptions = {},
): StepView[] {
  const { timeZone } = options;
  return ROW_CATALOG.filter((c) => light === null || c.light === light).map(
    (c) => {
      const row = r.rows.find((x) => x.id === c.id)!;
      let time = '';
      if (row.at != null && TOUCHED.includes(row.state)) {
        time =
          !isSteady(r.kind) && r.startedAt != null
            ? `+${Math.max(0, row.at - r.startedAt).toFixed(1)} s`
            : clockText(row.at, true, timeZone);
      }
      return {
        id: c.id,
        step: c.step,
        label: c.label,
        code: c.code,
        state: row.state,
        detail: stepText(row, r.kind),
        time,
      };
    },
  );
}

/** The log, newest first (the Log view), with each time in the Mac's clock. */
export function logViews(r: SwitchReadout, options: ReadoutTextOptions = {}) {
  return r.log
    .map((e) => ({
      time: clockText(e.at, true, options.timeZone),
      title: e.title,
      text: e.text,
    }))
    .reverse();
}

// 1.61 G3: one fact, "is a model ready?", was answered six ways. The header light and the
// MODEL pill read the readout's kind (lib/switch-readout.ts headerLight, modelPill); the
// words below are the other three: the model line, the warm-up line and, in
// lib/pulse-run-status.ts, the Pulse's "Model details" label.

export type ModelLineView = {
  model: string;
  name: string;
  /** In memory: Loaded, or back in memory but not counted yet. */
  loaded: boolean;
  /** No answer yet: drawn neutral, never green or gold. */
  checking: boolean;
  /** Being loaded by a switch that is running: drawn purple, like the pill. */
  working: boolean;
  text: string;
};

/** The model line ("GPT-OSS 20B · Loaded"): the model the readout reports on and where it
 * is. Memory numbers are never part of it: a number belongs to one attempt, and the
 * warm-up line (the load row) says it with that attempt's time. null when the payload
 * names no model. */
export function readoutModelLine(
  r: SwitchReadout,
  { name = modelLabel, timeZone }: ReadoutTextOptions = {},
): ModelLineView | null {
  // A held switch has not started: the model that keeps serving is the one it left.
  const model = r.kind === 'held' ? (r.from ?? r.to) : (r.to ?? r.from);
  if (!model) return null;
  const load = stateOf(r, 'load');
  const view = (
    loaded: boolean,
    text: string,
    checking = false,
    working = false,
  ) => ({
    model,
    name: name(model),
    loaded,
    checking,
    working,
    text,
  });
  switch (r.kind) {
    case 'checking':
      return view(false, 'Checking', true);
    case 'switching':
    case 'restoring':
      return load === 'ok'
        ? view(true, 'Loaded')
        : view(false, 'Loading', false, true);
    case 'failed':
      return view(false, 'Not loaded');
    case 'notready':
      if (load === 'ok') return view(true, 'Back in memory, not counted yet');
      return view(
        false,
        r.lastReadyAt == null
          ? 'Not loaded'
          : `Not loaded since ${clockText(r.lastReadyAt, false, timeZone)}`,
      );
    default:
      return view(true, 'Loaded');
  }
}

/** The warm-up line under the MODEL pill: what the switch is doing, why one waits, or the
 * last attempt with its own time ("Reload asked at 5:27:00 PM: Darkbloom said busy", the
 * load row). In memory but not counted yet it is the mock's one line, so a model that is
 * loaded never reads as news under a red pill. '' once the model is loaded and counted, and
 * while checking. */
export function readoutWarmLine(
  r: SwitchReadout,
  { name = modelLabel, timeZone }: ReadoutTextOptions = {},
): string {
  switch (r.kind) {
    case 'switching':
    case 'restoring':
    case 'failed':
      return r.now.text;
    case 'held': {
      const to = named(r.to, name);
      return to && r.nextTryAt != null
        ? `Switch to ${to} waits until ${clockText(r.nextTryAt, false, timeZone)}`
        : r.now.text;
    }
    case 'notready':
      return stateOf(r, 'load') === 'ok'
        ? 'Back in memory. Not counted yet.'
        : r.rows.find((x) => x.id === 'load')?.detail || r.now.text;
    default:
      return '';
  }
}

/** The MODEL pill. `idle`: the Mac's one Idle test (lib/glossary macStateFromPace) says
 * nothing was paid in 10 minutes; a ready model then reads Idle. A payment alone never
 * turns the pill green: Serving needs the model in memory (the Load light not red). */
export function pillView(
  r: SwitchReadout,
  idle = false,
): { tone: ReadoutTone; text: string } {
  const pill = modelPill(r);
  return pill.tone === 'ok' && idle ? { tone: 'ok', text: IDLE_WORD } : pill;
}

/** When the current attempt began, for the memory numbers a model line may show: the
 * switch's start, else the last second a model was ready, else since when it has been
 * ready. null when the payload says none. */
export const attemptSince = (r: SwitchReadout) =>
  r.startedAt ?? r.lastReadyAt ?? r.readySince ?? null;

/** The Pulse's run line from the readout: what the card's Now line says. */
export const readoutRunDetail = (r: SwitchReadout) =>
  [r.now.text, r.now.sub].filter(Boolean).join('. ');
