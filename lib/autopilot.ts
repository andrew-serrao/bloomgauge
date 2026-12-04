// Darkbloom Autopilot's card (components/dashboard/autopilot-card.tsx), from GET /api/autopilot
// (native/autopilot_view.py). Words keep to what this Mac observes: in Darkbloom's trial
// ("shadow") nothing moves; only active and transitioning mean Autopilot loads models.
// A Mac that hasn't joined sees no card: Join is one quiet row in More › Settings (Andrew,
// Oct 7: "the annoying 'join autopilot' banner that you cant get rid of").
import { ageText } from './age-text';
import type { SetupCardState } from './darkbloom-setup';

export type AutopilotPhase =
  | 'off'
  | 'waiting'
  | 'shadow'
  | 'active'
  | 'transitioning'
  | 'recovering'
  | 'paused'
  | 'unknown';
export type AutopilotEvent = {
  at: number;
  kind: string;
  phase: string | null;
  models: string[];
  reason: string | null;
  target: string | null;
  result: string | null;
  detail: string | null;
};
export type AutopilotCommand = {
  id: string;
  action: string;
  status: 'working' | 'done' | 'failed' | 'unconfirmed' | 'cancelled';
  detail: string;
  at: number;
  finishedAt: number | null;
  /** A running Join only: where Darkbloom is (native/autopilot_view.py join_stage). */
  stage: JoinStage | null;
  /** While it drains: requests Darkbloom is still waiting on, else null. */
  remaining: number | null;
  /** While it waits for a running request (stage 'waiting'): how long that request has run. */
  requestSeconds: number | null;
};
export type JoinStage = 'waiting' | 'draining' | 'checking' | 'confirming';
export type AutopilotResident = {
  model: string;
  residentSeconds: number | null;
  idleSeconds: number | null;
};
export type AutopilotView = {
  at: number;
  enrolled: boolean;
  phase: AutopilotPhase | null;
  version: string | null;
  cantTakeCommands: boolean;
  stale: boolean;
  /** Models Darkbloom offers while enrolled (every verified download). */
  models: number;
  resident: AutopilotResident[];
  operation: {
    reason: string | null;
    target: string | null;
    releasing: string[];
  } | null;
  operationWords: string | null;
  events: AutopilotEvent[];
  command: AutopilotCommand | null;
  canDisable: boolean;
  disableNote: string | null;
  /** "Join Darkbloom Autopilot" (Mac, not enrolled, not private-only, Darkbloom 0.9.16+). */
  canJoin: boolean;
  /** Instead of Join: 0.9.15's sentence, or the update note below 0.9.15. */
  joinNote: string | null;
  /** Darkbloom was approved and served on this Mac (setup is over). */
  served: boolean;
  remote: boolean;
};
/** A model or Manager command refused because of Autopilot (nothing was sent). */
export type AutopilotRefusal =
  | {
      code: 'autopilot';
      message: string;
      phase: string | null;
      choices: string[];
    }
  | { code: 'darkbloom-0.9.15'; message: string };

// Darkbloom 0.9.15 refuses `start --model` while enrolled. 0.9.16 accepts it but rewrites the
// enrolled set, so BloomGauge never suggests picking a model while enrolled: Turn off first.
export const MANUAL_LINE =
  'While you’re enrolled, Darkbloom doesn’t allow switching models by hand; BloomGauge’s Manager steps back.';
export const MANUAL_LINE_LATER =
  'While you’re enrolled, BloomGauge doesn’t switch models and its Manager steps back. Turn off Autopilot first to pick a model yourself.';
export const REFUSAL_LINE =
  'This Mac is enrolled in Darkbloom Autopilot, so BloomGauge doesn’t switch models. Turn off Autopilot first to pick a model yourself.';
// BK Guardian's words (guardian/autopilot), the same everywhere.
export const V0915_LINE =
  'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this and installs automatically.';
// No enrollment-floor sentence (Oct 7): no rules were ever published, and Darkbloom 0.9.18
// replaced the announcement.
/** Manual or Manager previewed while enrolled (Andrew, Oct 29: always a way back): Turn off
 * first, then the same preview's Confirm. */
export function wayBackLine(mode: 'manual' | 'manager'): string {
  return mode === 'manager'
    ? 'Autopilot is on. Turn it off, then Confirm to go back to the Manager.'
    : 'Autopilot is on. Turn it off, then pick your models and Confirm.';
}
export const DISABLE_CONFIRM =
  'Turn off Darkbloom Autopilot? The Manager can choose models again.';
export const FINISH_LINE = 'Pick one model in Model controls to finish.';
// Join (Andrew, Oct 1; BK Onboarding: only downloaded models). The Settings row's one line
// (Andrew, Oct 7). No earnings-floor sentence: Darkbloom 0.9.18 replaced that announcement
// (base rewards now need macOS 27; lib/macos27.ts).
// Beta 57 (Andrew, Oct 8, on Kydo's Slack post): Darkbloom's Autopilot earnings floor is
// Darkbloom's offer; say so, with its conditions, never as BloomGauge's promise.
// Beta 58 (Andrew, Oct 8 22:0x: "No need for so many words in the autopilot description"): one
// short line; the conditions are behind the ⓘ (CHOICE_TEXT). BK Release's review (Oct 9):
// Autopilot moves no models yet, so "may", never "decides" or "chooses"; until Nov 7 (PR #1392).
/** Shown wherever Autopilot is picked (Andrew, Oct 29): Darkbloom starts it in its trial
 * ("shadow") phase, which moves no models (native/autopilot.py). */
export const AUTOPILOT_SHADOW_NOTICE =
  'Shadow mode: Autopilot only watches for now. It makes no model changes yet; your Mac keeps the models it serves now.';
export const JOIN_LINE =
  'With Autopilot, Darkbloom may load or unload your models. Its offer: at least 110% of your recent daily pay, until Nov 7.';
// Beta 57 (Andrew, Oct 8): both are options at all times; BloomGauge never gets in the way of
// Darkbloom's offer. Behind the Autopilot row's ⓘ.
export const CHOICE_TEXT =
  'Autopilot: Darkbloom may load or unload your models, starting gradually. Its offer: at least 110% of your average daily paid work from the 7 days before you join, until Nov 7, on days with macOS 27, 90% uptime and 2+ models. Manager: BloomGauge keeps your best model running and switches only by rules you turn on. BloomGauge keeps this Mac running either way. Change any time.';
export const JOIN_CONFIRM =
  'Join Darkbloom Autopilot? Darkbloom will finish current work, restart, and check your downloaded models (a few minutes). It uses only models already on this Mac; nothing is downloaded. While you’re enrolled, models can’t be switched by hand (you can turn Autopilot off here anytime).';
// native/autopilot_view.py JOIN_WORKING: the result line while Darkbloom works.
export const JOIN_WORKING = 'Joining… Darkbloom is checking your models';

// Join's progress bar (1.64, Andrew Oct 24: "animations/logic for when users switch to
// autopilot"): three steps, the one Darkbloom is on lit. Only what the Mac can tell: the drain
// shows in daemon-state; the check and restart are one command that has not returned yet.
export const JOIN_STAGES = [
  'waiting',
  'draining',
  'checking',
  'confirming',
] as const;
/** The bar's three steps: a join waiting for a quiet moment is on the first one too. */
export const JOIN_BAR = ['draining', 'checking', 'confirming'] as const;
export const JOIN_STEP_LABELS: Record<JoinStage, string> = {
  waiting: 'Finish work',
  draining: 'Finish work',
  checking: 'Check models',
  confirming: 'Confirm',
};
export const JOIN_TIP =
  'BloomGauge starts the join only when no long request is running, so your Mac keeps earning until then (you can cancel while it waits). Then Darkbloom finishes current work, checks the models already on this Mac and restarts. Nothing is downloaded. Model changes wait meanwhile.';

/** Under the bar while Darkbloom drains: how many requests it waits on, if it says. */
export function joinWaiting(command: AutopilotCommand): string {
  if (command.stage === 'waiting') {
    const m = Math.floor((command.requestSeconds ?? 0) / 60);
    return m >= 1
      ? `Waiting for a request to end · ${m} min`
      : 'Waiting for a request to end';
  }
  const n = command.remaining;
  if (command.stage !== 'draining' || n == null || n <= 0) return '';
  return n === 1 ? '1 request running' : `${n} requests running`;
}

/** The person's own Join while it runs: its command, else null. */
export function joiningCommand(
  view: Pick<AutopilotView, 'command' | 'enrolled'> | null,
): AutopilotCommand | null {
  const c = view?.command;
  return c && c.action === 'enable' && c.status === 'working' ? c : null;
}

/** A Join that ended without enrolling (Darkbloom refused, or never confirmed): its result with
 * Try again, until dismissed or the Mac's 10-minute result window ends. */
export function joinProblem(
  view: Pick<AutopilotView, 'command' | 'enrolled'> | null,
): AutopilotCommand | null {
  const c = view?.command;
  return view &&
    !view.enrolled &&
    c &&
    c.action === 'enable' &&
    (c.status === 'failed' || c.status === 'unconfirmed')
    ? c
    : null;
}

/** 0, 1 or 2: the lit step of the progress bar; steps before it are done. */
export function joinStep(stage: JoinStage | null): number {
  if (stage === 'waiting') return 0;
  const i = stage ? JOIN_BAR.indexOf(stage) : 1;
  return i < 0 ? 1 : i;
}

/** "just started", "2 min": how long the Join has run, from the Mac's own clock reading. */
export function joinElapsed(command: AutopilotCommand, at: number): string {
  const seconds = Math.max(0, at - command.at);
  if (seconds < 60) return 'just started';
  const minutes = Math.floor(seconds / 60);
  return minutes < 60
    ? `${minutes} min`
    : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

const PHASES: readonly string[] = [
  'off',
  'waiting',
  'shadow',
  'active',
  'transitioning',
  'recovering',
  'paused',
  'unknown',
];
// autopilot.operation_words (native/autopilot.py), for a reading without its words.
const REASONS: Record<string, string> = {
  demand: 'demand is up',
  bootstrap: 'first model for this Mac',
  protected_floor: 'keeping enough Macs warm',
  idle_surplus: 'no demand for an hour',
};

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const text = (v: unknown): string | null =>
  typeof v === 'string' && v.trim() ? v : null;
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const strings = (v: unknown): string[] =>
  Array.isArray(v)
    ? v.filter((s): s is string => typeof s === 'string' && !!s)
    : [];
const numberOrNull = (v: unknown) => (finite(v) ? v : null);

function readEvent(v: unknown): AutopilotEvent | null {
  if (!record(v) || !finite(v.at) || !text(v.kind)) return null;
  return {
    at: v.at,
    kind: v.kind as string,
    phase: text(v.phase),
    models: strings(v.models),
    reason: text(v.reason),
    target: text(v.target),
    result: text(v.result),
    detail: text(v.detail),
  };
}

function readCommand(v: unknown): AutopilotCommand | null {
  if (
    !record(v) ||
    !text(v.id) ||
    !text(v.action) ||
    !['working', 'done', 'failed', 'unconfirmed', 'cancelled'].includes(
      v.status as string,
    ) ||
    !finite(v.at)
  )
    return null;
  return {
    id: v.id as string,
    action: v.action as string,
    status: v.status as AutopilotCommand['status'],
    detail: text(v.detail) ?? '',
    at: v.at,
    finishedAt: numberOrNull(v.finishedAt),
    stage: (JOIN_STAGES as readonly unknown[]).includes(v.stage)
      ? (v.stage as JoinStage)
      : null,
    requestSeconds:
      typeof v.requestSeconds === 'number' &&
      Number.isFinite(v.requestSeconds) &&
      v.requestSeconds >= 0
        ? v.requestSeconds
        : null,
    remaining:
      typeof v.remaining === 'number' &&
      Number.isInteger(v.remaining) &&
      v.remaining >= 0
        ? v.remaining
        : null,
  };
}

/** GET /api/autopilot, checked; null when it isn't a reading. */
export function readAutopilot(value: unknown): AutopilotView | null {
  if (
    !record(value) ||
    !finite(value.at) ||
    typeof value.enrolled !== 'boolean'
  )
    return null;
  const phase = PHASES.includes(value.phase as string)
    ? (value.phase as AutopilotPhase)
    : null;
  const op = record(value.operation) ? value.operation : null;
  return {
    at: value.at,
    enrolled: value.enrolled,
    phase,
    version: text(value.version),
    cantTakeCommands: value.cantTakeCommands === true,
    stale: value.stale === true,
    models:
      finite(value.models) && value.models >= 0 ? Math.round(value.models) : 0,
    resident: (Array.isArray(value.resident) ? value.resident : [])
      .filter(record)
      .filter((r) => !!text(r.model))
      .map((r) => ({
        model: r.model as string,
        residentSeconds: numberOrNull(r.residentSeconds),
        idleSeconds: numberOrNull(r.idleSeconds),
      })),
    operation: op
      ? {
          reason: text(op.reason),
          target: text(op.target),
          releasing: strings(op.releasing),
        }
      : null,
    operationWords: text(value.operationWords),
    events: (Array.isArray(value.events) ? value.events : [])
      .map(readEvent)
      .filter((e): e is AutopilotEvent => !!e),
    command: readCommand(value.command),
    canDisable: value.canDisable === true,
    disableNote: text(value.disableNote),
    canJoin: value.canJoin === true,
    joinNote: text(value.joinNote),
    served: value.served === true,
    remote: value.remote === true,
  };
}

export function operationWords(
  view: Pick<AutopilotView, 'operation' | 'operationWords'>,
): string {
  return (
    view.operationWords ??
    REASONS[view.operation?.reason ?? ''] ??
    'Darkbloom asked for it'
  );
}

const modelsWord = (n: number) =>
  n > 0 ? `all ${n} downloaded` : 'all downloaded';

/** The card's main sentence for the phase. */
export function phaseLine(
  view: Pick<
    AutopilotView,
    'phase' | 'models' | 'operation' | 'operationWords'
  >,
  label: (model: string) => string = (m) => m,
): string {
  switch (view.phase) {
    case 'shadow':
      return `Darkbloom Autopilot trial (watching only): Darkbloom offers ${modelsWord(view.models)} models and records what it would change. Nothing moves yet; your idle setting still applies. BloomGauge keeps your model loaded.`;
    case 'waiting':
      return 'Enrolled in Darkbloom Autopilot; waiting for Darkbloom to start it.';
    case 'active':
      return view.models > 0
        ? `Autopilot manages which of your ${view.models} models are loaded.`
        : 'Autopilot manages which of your models are loaded.';
    case 'transitioning': {
      const target = view.operation?.target;
      return target
        ? `Loading ${label(target)}: ${operationWords(view)}.`
        : `Changing models: ${operationWords(view)}.`;
    }
    case 'paused':
      return 'Paused: models stay as they are.';
    case 'recovering':
      return 'Darkbloom is finishing a model change it started.';
    case 'off':
      return 'Darkbloom Autopilot is off on this Mac.';
    default:
      return 'Enrolled in Darkbloom Autopilot. Its current state isn’t available right now.';
  }
}

const is0915 = (v: Pick<AutopilotView, 'version' | 'cantTakeCommands'>) =>
  v.cantTakeCommands || /^0\.9\.15(\D|$)/.test(v.version ?? '');

/** What enrollment means for picking a model, by Darkbloom version. */
export function manualLine(
  view: Pick<AutopilotView, 'version' | 'cantTakeCommands'>,
): string {
  return is0915(view) ? MANUAL_LINE : MANUAL_LINE_LATER;
}

/** Every line the card shows under its title, in order. */
export function autopilotLines(
  view: AutopilotView,
  label: (model: string) => string = (m) => m,
): string[] {
  const lines = [phaseLine(view, label)];
  if (view.cantTakeCommands) lines.push(V0915_LINE);
  if (view.enrolled) lines.push(manualLine(view));
  return lines;
}

/** "Loaded now: …" while enrolled; null when nothing is loaded or it isn't known. */
export function residentLine(
  view: Pick<AutopilotView, 'enrolled' | 'resident'>,
  label: (model: string) => string = (m) => m,
): string | null {
  if (!view.enrolled || !view.resident.length) return null;
  return `Loaded now: ${view.resident.map((r) => label(r.model)).join(', ')}.`;
}

const PHASE_EVENT: Record<string, string> = {
  waiting: 'Enrolled; waiting for Darkbloom',
  shadow: 'Trial started (watching only)',
  active: 'Autopilot started choosing models',
  transitioning: 'Changing models',
  recovering: 'Finishing a model change',
  paused: 'Paused',
  off: 'Autopilot turned off',
};

/** One journal row in plain words (never Darkbloom's internal codes). */
export function eventLine(
  e: AutopilotEvent,
  label: (model: string) => string = (m) => m,
): string {
  if (e.kind === 'phase') return PHASE_EVENT[e.phase ?? ''] ?? 'State changed';
  if (e.kind === 'loaded')
    return e.models.length
      ? `Loaded: ${e.models.map(label).join(', ')}`
      : 'No model loaded';
  if (e.kind === 'command') {
    const why = REASONS[e.reason ?? ''];
    const what = e.target ? `Loading ${label(e.target)}` : 'Model change';
    const outcome =
      e.result === 'succeeded'
        ? ' (done)'
        : e.result === 'failed'
          ? ' (didn’t finish)'
          : '';
    return `${what}${why ? `: ${why}` : ''}${outcome}`;
  }
  if (e.kind === 'disable')
    return e.result === 'working'
      ? 'You asked to turn Autopilot off'
      : e.result === 'done'
        ? 'Turned off from BloomGauge'
        : 'Turning off didn’t complete';
  if (e.kind === 'enable')
    return e.result === 'working'
      ? 'You asked to join Autopilot'
      : e.result === 'done'
        ? 'Joined from BloomGauge'
        : 'Joining didn’t complete';
  return 'Autopilot change';
}

/** Recent rows without repeats of the same words in a row, newest first. */
export function recentEvents(
  view: Pick<AutopilotView, 'events'>,
  limit = 5,
  label: (model: string) => string = (m) => m,
): { at: number; line: string }[] {
  const out: { at: number; line: string }[] = [];
  for (const e of view.events) {
    const line = eventLine(e, label);
    if (out.length && out[out.length - 1].line === line) continue;
    out.push({ at: e.at, line });
    if (out.length >= limit) break;
  }
  return out;
}

/** After setup: never during a new install's setup (hidden while Overview shows the Getting
 * ready or consent card), and not until Darkbloom was approved and served on this Mac
 * (BK Onboarding). */
function afterSetup(
  view: AutopilotView | null,
  setupCard: Pick<SetupCardState, 'card'>,
): view is AutopilotView {
  if (!view || !view.served) return false;
  return setupCard.card !== 'getting-ready' && setupCard.card !== 'consent';
}

/** The card's compact line on the Pulse shows only while enrolled, or with the result of the
 * person's own Turn off; on Control › Now only that result (an enrolled Mac's Control tab is
 * the Autopilot notice). A Mac that hasn't joined gets no card (Andrew, Oct 7): Join is the
 * quiet row in More › Settings (autopilotJoinShown). */
export function autopilotCardShown(
  view: AutopilotView | null,
  setupCard: Pick<SetupCardState, 'card'>,
): boolean {
  if (!afterSetup(view, setupCard)) return false;
  return view.enrolled || view.command?.action === 'disable';
}

/** More › Settings' "Darkbloom Autopilot" row (#autopilot): on the Mac, after setup, for a Mac
 * that hasn't joined (Join, or why not yet), and while the person's own Join runs or just
 * finished (its result, even once enrolled). */
export function autopilotJoinShown(
  view: AutopilotView | null,
  setupCard: Pick<SetupCardState, 'card'>,
): boolean {
  if (!afterSetup(view, setupCard) || view.remote) return false;
  if (view.command?.action === 'enable') return true;
  return !view.enrolled && (view.canJoin || !!view.joinNote);
}

/**
 * While this Mac is enrolled in Darkbloom Autopilot (its trial "shadow" phase included),
 * the Models tab shows only AUTOPILOT_MODELS_LINE, Turn off, and the read-only Model
 * demand (AJ, TRIM-UI): no candidate tables, switch rules or model controls.
 */
// Beta 58 (Andrew, Oct 8 22:0x): short; the phase is in the pill and Turn off is right below.
export const AUTOPILOT_MODELS_LINE = 'Darkbloom manages which of this Mac’s models are loaded.';
export function autopilotOwnsModels(view: AutopilotView | null): boolean {
  return !!view && view.enrolled;
}
/** The notice's first sentence by phase: the trial watches, waiting/paused Autopilot isn't
 * choosing anything yet, and only active/transitioning/recovering is "choosing models". */
export function autopilotModelsLine(view: AutopilotView): string {
  switch (view.phase) {
    case 'shadow':
      return 'Autopilot is on. Darkbloom is only watching for now.';
    case 'waiting':
      return 'Autopilot is on. Darkbloom hasn’t started it yet.';
    case 'paused':
      return 'Autopilot is paused.';
    case 'active':
    case 'transitioning':
    case 'recovering':
      return AUTOPILOT_MODELS_LINE;
    default:
      return 'Autopilot is on.';
  }
}

/** The Earnings pulse's line: never the Join offer, only an enrolled Mac or a Turn off's
 * result (the same rule as the card it links to). */
export function autopilotCompactShown(
  view: AutopilotView | null,
  setupCard: Pick<SetupCardState, 'card'>,
): boolean {
  return autopilotCardShown(view, setupCard);
}

/** How useAutopilotView reads now: 'poll' on a shown screen in a visible page; 'once' for
 * More › Settings' row when its screen is shown in a hidden page and nothing was read yet (one
 * GET, no polling: the row is the only way to join, so it doesn't wait for the window, and a
 * check of a hidden page sees it; Oct 7, BK Main's live check found no row); else nothing. */
export function autopilotRead({
  active,
  visible,
  known,
  readHidden,
}: {
  active: boolean;
  visible: boolean;
  known: boolean;
  readHidden: boolean;
}): 'poll' | 'once' | null {
  if (!active) return null;
  if (visible) return 'poll';
  return readHidden && !known ? 'once' : null;
}

export const joinRequest = (requestId: string) => ({
  action: 'enable' as const,
  requestId,
});

export const disableRequest = (requestId: string) => ({
  action: 'disable' as const,
  requestId,
});

/** An Autopilot refusal payload (autopilot.payload(): {code: 'autopilot', phase, choices,
 * error} or {code: 'darkbloom-0.9.15', version, error}), else null. */
export function refusalPayload(body: unknown): AutopilotRefusal | null {
  if (!record(body)) return null;
  const message = text(body.error) ?? '';
  if (body.code === 'darkbloom-0.9.15')
    return { code: 'darkbloom-0.9.15', message: V0915_LINE };
  if (body.code !== 'autopilot') return null;
  // No choices while an Autopilot command runs (S1a sends []): wait, don't offer Turn off.
  const choices = Array.isArray(body.choices)
    ? strings(body.choices).filter((c) => ['disable', 'keep'].includes(c))
    : ['disable', 'keep'];
  return {
    code: 'autopilot',
    message: message || REFUSAL_LINE,
    phase: text(body.phase),
    choices,
  };
}

/** S1a's refusal codes from POST /api/model-control or /api/optimizer/control (409). */
export function autopilotRefusal(
  status: number,
  body: unknown,
): AutopilotRefusal | null {
  return status === 409 ? refusalPayload(body) : null;
}

/** The refusal a model change gets now, from GET /api/model-control
 * (providerControl.autopilot.refusal, provider_control.autopilot_view): Model controls show
 * the banner before a pick, because the pick and Start buttons are off while enrolled. */
export function modelControlsRefusal(
  control: unknown,
): AutopilotRefusal | null {
  const provider = record(control) ? control.providerControl : null;
  const autopilot = record(provider) ? provider.autopilot : null;
  return refusalPayload(record(autopilot) ? autopilot.refusal : null);
}

/** The same for the Manager card, from GET /api/optimizer/control: its `autopilot.refusal`,
 * else an On blocker with an Autopilot code (optimizer_control.py). */
export function managerRefusal(control: unknown): AutopilotRefusal | null {
  if (!record(control)) return null;
  const autopilot = record(control.autopilot) ? control.autopilot : null;
  const fromView = refusalPayload(autopilot ? autopilot.refusal : null);
  if (fromView) return fromView;
  const automatic = record(control.automatic) ? control.automatic : null;
  const blocker =
    automatic && record(automatic.blocker) ? automatic.blocker : null;
  return blocker
    ? refusalPayload({
        code: blocker.code,
        phase: blocker.phase,
        error: automatic!.detail,
        ...(Array.isArray(blocker.choices) ? { choices: blocker.choices } : {}),
      })
    : null;
}

// "Keep Autopilot" hides the banner for that refusal while this page stays open.
const kept = new Set<string>();
export const refusalKey = (r: AutopilotRefusal) =>
  r.code === 'autopilot'
    ? `autopilot:${r.phase ?? ''}:${r.choices.join(',')}`
    : r.code;
export const refusalKept = (r: AutopilotRefusal) => kept.has(refusalKey(r));
export function keepRefusal(r: AutopilotRefusal) {
  kept.add(refusalKey(r));
}

export const RUNNING_LINE =
  'Darkbloom Autopilot is changing the models on this Mac. BloomGauge sent nothing and waits until it finishes.';

/** The banner's sentence for a refusal (BloomGauge's words, never a Terminal command). */
export function refusalLine(refusal: AutopilotRefusal): string {
  if (refusal.code === 'darkbloom-0.9.15') return V0915_LINE;
  return refusal.choices.includes('disable') ? REFUSAL_LINE : RUNNING_LINE;
}

/** How long ago a journal row was, for a list that spans up to 30 days. */
export function eventAge(at: number, now = Date.now() / 1000): string {
  return ageText(Math.min(at, now), now).replace(/^Just now$/, 'just now');
}
