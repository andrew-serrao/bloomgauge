// Beta 59 Control › Now: tap a mode to PREVIEW it, then ONE Confirm (Andrew, Oct 10 and the
// approved phone mock work/beta59/mock/modes-59-mock2.html; BK Guardian's checklist A–E2).
// Pure: the preview is page state only (nothing is sent until Confirm), the Confirm bar's words
// say what will happen, and the Confirm body is native/mode_confirm.py's one request.
// Its one runtime import is a pure file: node tests load it with tools/ts-resolve.mjs.
import { writesNote } from './disk-writes';
import { stepInfo, tagText, type StepInput } from './estimate-source';

export type Mode59 = 'manual' | 'manager' | 'autopilot';
export type RunFor = 0 | 1 | 4 | 8;
export type Then = 'previous' | 'manager' | 'autopilot';

/** Darkbloom's Gemma 4 26B (Andrew, Oct 10). */
export const GEMMA = 'gemma-4-26b-qat-4bit';

export const RUN_FOR_CHOICES: readonly { value: RunFor; label: string }[] = [
  { value: 0, label: 'Until I change it' },
  { value: 1, label: '1 h' },
  { value: 4, label: '4 h' },
  { value: 8, label: '8 h' },
];
export const THEN_CHOICES: readonly { value: Then; label: string }[] = [
  { value: 'previous', label: 'Back to what runs now' },
  { value: 'manager', label: 'Manager' },
  { value: 'autopilot', label: 'Autopilot' },
];

export const RESTART = 'Darkbloom restarts: a few minutes without work.';
/** Under the estimate when 2+ models are ticked (Andrew's interview answer 1). */
export const SET_NOTE =
  'Estimate for the set, not a promise. Each model gets less work when two run together, and the base reward is lower.';
/** Timed runs are one model in 59 (sets: 1.60). */
export const TIMED_ONE_MODEL = 'Run for a set time: one model for now.';
export const CHANGE_LINE = 'Only to move now. Go back any time.';
/** Home sources a person set (native/manager.py PIN_SOURCES + CHOSEN_SOURCE): your pick. */
export const HELD_SOURCES: readonly string[] = ['manual', 'external', 'chosen'];
/** The Manager's first choice: it runs the recommended model (native/recommend.py). */
export const RECOMMENDED = 'recommended';
/** Under the Manager's two choices (Andrew, Oct 29: Recommended or a model you pick). */
export const RECOMMENDED_LINE =
  'The model that pays best now. Moves only when another pays clearly more for 15 minutes.';
export const PICK_LINE =
  'One model you choose. The Manager keeps it running and never switches away.';

/** What is applied now, as the page reads it (GET /api/optimizer/control, /api/model-control,
 * /api/autopilot). */
export type Applied = {
  mode: Mode59;
  /** The models Darkbloom serves now ([] when stopped or unknown). */
  serving: string[];
  /** Darkbloom is running. */
  running: boolean;
  /** The Manager's home model now, if any (while it runs Recommended: the model it runs). */
  home: string | null;
  /** The Manager runs the recommended model (recommend.following). */
  following?: boolean;
  /** The model recommended now, if any. */
  recommended?: string | null;
  /** `home` is a model you chose (your pick): the Manager never switches away from it. */
  held?: boolean;
  /** With the Manager off: the model On would take over with (a selection it can't hold). */
  takeover: string | null;
  /** Enrolled in Darkbloom Autopilot. */
  enrolled: boolean;
  /** Autopilot can be joined from here (the Mac, a supported Darkbloom). */
  canJoin: boolean;
  /** With the Manager off: why it can't come on now (the control status's one line), else
   * null. Shown in the Manager preview, Confirm disabled. */
  managerBlock?: string | null;
  /** The block is Darkbloom still offering more models than the launch agent names (the status's
   * blocker 'wider-list'): a pick replaces that list, so Change model isn't held back by it
   * (native/mode_confirm.py lets it through). */
  pickClears?: boolean;
  /** The model the launch agent names (the control status's currentModel). Under that list it is
   * not what runs, yet the Mac takes it as what runs and drops a change to it. */
  current?: string | null;
  /** The Manager has never run here (no saved plan): Change model and "Then: Manager" wait
   * for its first On (native/mode_confirm.py refuses them). */
  firstPlan?: boolean;
  /** A trial or a switch-rule trip is running and "Go back now" can end it. With the Manager
   * serving a model other than its home, picking the home in Change model then goes back to it
   * (native/mode_confirm.py ends the trip); otherwise that pick is dropped as no change. */
  endable?: boolean;
};

/** The "Then" choices that can't work here, with why (native/mode_confirm.py's refusals). */
export function thenUnavailable(
  applied: Applied,
): Partial<Record<Then, string>> {
  return {
    ...(applied.firstPlan
      ? {
          manager:
            'Turn the Manager on once first, then it can take over after a run.',
        }
      : {}),
    ...(!applied.canJoin
      ? { autopilot: 'Autopilot can’t be joined from here.' }
      : {}),
  };
}

/** Darkbloom serves 3+ models: a timed run can't start from there (manual_selection.admit). */
export const SEVERAL_SERVING =
  'Darkbloom is serving several models. Run one model first, then run another for a set time.';

/** While enrolled in Darkbloom Autopilot, Manual's and the Manager's Confirm is refused (the
 * Autopilot check, nothing sent): turning Autopilot off comes first. */
export const AUTOPILOT_FIRST = 'Turn off Darkbloom Autopilot first.';

export type Preview = {
  mode: Mode59;
  /** Manual: the ticked models. */
  picks: string[];
  runFor: RunFor;
  then: Then;
  /** Manager: "Change model" ('' = Select model: no move). */
  change: string;
  /** Manager: "Home model" ('' = the Manager's own). */
  home: string;
  /** Manager: RECOMMENDED or a model you pick. */
  run: string;
};

/** Which of the Manager's two choices is on now: your pick, else Recommended ('' while the
 * Manager is off or not yet following: Confirm then keeps its own takeover, and the page shows
 * Recommended, which it follows from then on). */
export function currentRun(applied: Applied): string {
  if (applied.held && applied.home) return applied.home;
  return applied.following ? RECOMMENDED : '';
}

/** The Run choice as it will be sent: only a change from what is applied (the Manager off: any). */
export function runChoice(applied: Applied, p: Preview): string {
  if (!p.run) return '';
  return applied.mode !== 'manager' || p.run !== currentRun(applied) ? p.run : '';
}

/** The "Home model" list: available models in the Manager's saved pool (`pool`, the control
 * status's `selected`; empty: no plan yet, every available model), plus the home it has now. The
 * Manager holds only pool models (BK Guardian, Oct 13). */
export function homeChoices<M extends { id: string; available: boolean }>(
  models: readonly M[],
  pool: readonly string[],
  current: string | null = null,
): M[] {
  return models.filter(
    (m) =>
      m.id === current ||
      (m.available && (!pool.length || pool.includes(m.id))),
  );
}

/** Where a timed run goes after, until you choose: the Manager when it is on now, so End trial
 * (or the time running out) turns it back on (Andrew, Oct 16); else back to what runs. */
export function defaultThen(applied: Applied): Then {
  return applied.mode === 'manager' && !thenUnavailable(applied).manager
    ? 'manager'
    : 'previous';
}

export function startPreview(
  mode: Mode59,
  applied: Applied,
  previous: Preview | null = null,
): Preview {
  return {
    mode,
    picks: previous?.picks.length ? [...previous.picks] : [...applied.serving],
    runFor: previous?.runFor ?? 0,
    then: previous?.then ?? defaultThen(applied),
    change: previous?.change ?? '',
    home: previous?.home || applied.home || '',
    run: previous?.run ?? currentRun(applied),
  };
}

export function sameSet(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((m) => b.includes(m));
}

/** Timed runs take one model (sets in 1.60). */
export const timedAllowed = (picks: readonly string[]) => picks.length === 1;

/** The run's choices as sent: a timed run needs one model; 'then' only with a time. */
export function timedChoice(p: Preview): { runFor: RunFor; then?: Then } {
  return p.runFor && timedAllowed(p.picks)
    ? { runFor: p.runFor, then: p.then }
    : { runFor: 0 };
}

/** `note`: a caution under the line (starting a Qwen model: it writes far more to the SSD). */
export type ConfirmLine = { text: string; ready: boolean; note?: string } | null;

const joined = (ids: readonly string[], name: (id: string) => string) =>
  ids.map(name).join(' + ');

/** Change model = the home while the Manager is away from it on a trial or rule trip you can end:
 * a way back, not a trip (native/mode_confirm.py ends the trip). Only with the home as it is now. */
export function goesHome(applied: Applied, p: Preview): boolean {
  const single = applied.serving.length === 1 ? applied.serving[0] : null;
  return (
    applied.mode === 'manager' &&
    !!applied.endable &&
    !!applied.home &&
    p.change === applied.home &&
    (!p.home || p.home === applied.home) &&
    single !== null &&
    single !== applied.home
  );
}

/** The Manager's "Change model" as it will be sent: none when it is what runs or the home it
 * goes back to by itself (native/mode_confirm.py drops those too), unless it is the way back from
 * a trip you can end (goesHome). */
export function effectiveChange(applied: Applied, p: Preview): string {
  if (goesHome(applied, p)) return p.change;
  const home = p.home || applied.home;
  const single = applied.serving.length === 1 ? applied.serving[0] : null;
  // Under a wider list `serving` is that whole list, yet the Mac takes the model the launch agent
  // names as what runs (native/mode_confirm.py): a change to it is no change there either.
  const running = single ?? (applied.pickClears ? (applied.current ?? null) : null);
  return p.change && p.change !== running && p.change !== home ? p.change : '';
}

/** A Change model pick gets past the block that is only the list Darkbloom still offers, unless
 * the Manager has never run: its first On comes first, and that is what the block holds back. */
const pickClearsBlock = (applied: Applied, change: string) =>
  !!change && !!applied.pickClears && !applied.firstPlan;

/** The home choice as it will be sent: only a change from what the Manager has now. */
export function homeChoice(applied: Applied, p: Preview): string {
  const run = runChoice(applied, p);
  if (run && run !== RECOMMENDED)
    return applied.held && run === applied.home && applied.mode === 'manager' ? '' : run;
  return p.home && p.home !== applied.home ? p.home : '';
}

/** Run = Recommended, as it will be sent (`follow`). */
export const followChoice = (applied: Applied, p: Preview): boolean =>
  runChoice(applied, p) === RECOMMENDED;

/** The Confirm bar's line: what happens (Andrew: "the Confirm button says what happens"), or
 * null when the preview changes nothing (no bar). `ready: false`: shown, Confirm disabled. */
export function confirmText(
  applied: Applied,
  p: Preview,
  name: (id: string) => string,
): ConfirmLine {
  const line = confirmBody(applied, p, name);
  const note = line?.ready ? writesNote(startsIds(applied, p)) : null;
  return line && note ? { ...line, note } : line;
}

/** The models Confirm would start that aren't running now. */
function startsIds(applied: Applied, p: Preview): string[] {
  if (p.mode === 'manual')
    return p.picks.filter((id) => !applied.running || !applied.serving.includes(id));
  if (p.mode !== 'manager') return [];
  const single = applied.serving.length === 1 ? applied.serving[0] : null;
  const ids = [effectiveChange(applied, p), homeChoice(applied, p)];
  // Turning the Manager on moves to its home.
  if (applied.mode !== 'manager') ids.push(p.home || applied.home || '');
  return ids.filter((id) => id && id !== single);
}

function confirmBody(
  applied: Applied,
  p: Preview,
  name: (id: string) => string,
): ConfirmLine {
  if (applied.enrolled && p.mode !== 'autopilot')
    return { text: AUTOPILOT_FIRST, ready: false };
  if (p.mode === 'manual') {
    if (!p.picks.length) return { text: 'Choose a model.', ready: false };
    const names = joined(p.picks, name);
    const { runFor, then } = timedChoice(p);
    const unchanged = applied.running && sameSet(p.picks, applied.serving);
    if (runFor) {
      if (!applied.running)
        return {
          text: 'Start a model first, then run another for a set time.',
          ready: false,
        };
      if (unchanged)
        return {
          text: `${names} is running now. Pick another model to run for a set time.`,
          ready: false,
        };
      if (applied.serving.length >= 3)
        return { text: SEVERAL_SERVING, ready: false };
      const blocked = then ? thenUnavailable(applied)[then] : undefined;
      if (blocked) return { text: blocked, ready: false };
      const back = applied.serving.length
        ? joined(applied.serving, name)
        : 'what runs now';
      const after =
        then === 'manager'
          ? 'the Manager'
          : then === 'autopilot'
            ? 'Autopilot'
            : `back to ${back}`;
      return {
        text: `Run ${names} for ${runFor} h, then ${after}. ${RESTART}`,
        ready: true,
      };
    }
    if (unchanged)
      return applied.mode === 'manual'
        ? null
        : {
            text: `Turn the Manager off. ${names} keeps running: nothing restarts.`,
            ready: true,
          };
    if (!applied.running)
      return {
        text: `Start Darkbloom with ${names}: a few minutes before work.`,
        ready: true,
      };
    return { text: `Run ${names}. ${RESTART}`, ready: true };
  }
  if (p.mode === 'manager') {
    const single = applied.serving.length === 1 ? applied.serving[0] : null;
    const change = effectiveChange(applied, p);
    const newHome = homeChoice(applied, p);
    const home = p.home || applied.home;
    if (
      applied.mode !== 'manager' &&
      applied.managerBlock &&
      !pickClearsBlock(applied, change)
    )
      return { text: applied.managerBlock, ready: false };
    if (followChoice(applied, p)) {
      const now = applied.recommended ? ` (${name(applied.recommended)} now)` : '';
      return applied.mode === 'manager'
        ? {
            text: `Run the recommended model${now}. The Manager moves only when another model pays clearly more for 15 minutes.`,
            ready: true,
          }
        : {
            text: `Turn the Manager on and run the recommended model${now}. Nothing restarts until another model pays clearly more for 15 minutes.`,
            ready: true,
          };
    }
    if (change && applied.firstPlan)
      return {
        text: 'Turn the Manager on once first, then change its model.',
        ready: false,
      };
    if (change && !applied.running)
      return {
        text: 'Darkbloom is stopped. Start a model first, then change it.',
        ready: false,
      };
    if (change && goesHome(applied, p))
      return { text: `Go back to ${name(change)} now. ${RESTART}`, ready: true };
    if (change)
      return applied.mode === 'manager'
        ? {
            text: `Run ${name(change)} now${home ? `; ${name(home)} stays the Manager’s model` : ''}. ${RESTART}`,
            ready: true,
          }
        : {
            text: `Turn the Manager on and run ${name(change)} now. ${RESTART}`,
            ready: true,
          };
    if (applied.mode === 'manager') {
      if (!newHome) return null;
      return single === newHome
        ? {
            text: `Run ${name(newHome)}. The Manager keeps it and won’t switch away. It’s already running: nothing restarts.`,
            ready: true,
          }
        : {
            text: `Run ${name(newHome)}. The Manager moves to it and won’t switch away. ${RESTART}`,
            ready: true,
          };
    }
    const target = applied.takeover
      ? newHome || applied.takeover
      : newHome || null;
    if (target && target !== single)
      return {
        text: `Turn the Manager on and start ${name(target)} alone. ${RESTART}`,
        ready: true,
      };
    if (single && (target === single || !home || home === single))
      return {
        text: `Turn the Manager on. ${name(single)} is already running: nothing restarts.`,
        ready: true,
      };
    if (home && home !== single)
      return {
        text: `Turn the Manager on. It moves to ${name(home)}. ${RESTART}`,
        ready: true,
      };
    return { text: 'Turn the Manager on.', ready: true };
  }
  if (applied.enrolled || !applied.canJoin) return null;
  return {
    text: `Join Darkbloom Autopilot. It starts in shadow mode: it watches and changes no models yet. BloomGauge stops switching. ${RESTART}`,
    ready: true,
  };
}

/** A preview that changes something from what is applied: another mode, other models, a timed
 * run, or the Manager's Change model or Home model as they would be sent. */
export function previewChanges(applied: Applied, p: Preview): boolean {
  return (
    p.mode !== applied.mode ||
    !sameSet(p.picks, applied.serving) ||
    timedChoice(p).runFor > 0 ||
    (p.mode === 'manager' &&
      (!!effectiveChange(applied, p) ||
        !!homeChoice(applied, p) ||
        followChoice(applied, p)))
  );
}

/** The line the Confirm bar shows, or null for no bar (polish 1.62, 21): only with something
 * to confirm. That is a change Confirm can send (`ready`), or your preview that changes
 * something, whose line says what is missing and whose Cancel drops it. Not "Choose a model."
 * with a disabled Confirm in Manual with nothing serving and nothing previewed. Every ready
 * line still shows, so Confirm stays the one way to send any change. */
export function confirmBarLine(
  line: ConfirmLine,
  applied: Applied,
  preview: Preview | null,
): ConfirmLine {
  if (!line || line.ready) return line;
  return preview && previewChanges(applied, preview) ? line : null;
}

// ---- Expected earnings (checklist E, E2) ----

/** The part of GET /api/model-insights a row reads (lib/model-insights ModelInsight). */
export type InsightRow = {
  id: string;
  observed?: { usdPerWarmHour: number | null; warmHours?: number } | null;
  incomeNext8h?: { usdPerWarmHour: number | null } | null;
  /** native/expected_pay.py: this Mac's recent pay, else Macs like yours priced by tokens. */
  expected?: {
    usdPerHour: number;
    low: number;
    high: number;
    tier: 'own' | 'class' | 'network';
    switchable: boolean;
    /** source 'shared': Macs like yours' real pay; ownWeight: #171's blend. */
    basis?: { source?: string; ownWeight?: number; macs?: number } | null;
  } | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
/** Fewer warm hours than this on a model is thin data: "not enough data". */
export const MIN_WARM_HOURS = 1;

/** One model's ≈ $/h: the expected pay (its own recent pay, else Macs like yours; not the rough
 * network-wide one), else the next-8-hour estimate (it stays warm), else what it earned here per
 * warm hour (28 days, at least MIN_WARM_HOURS); null: not enough data. */
export function modelEstimate(
  row: InsightRow | null | undefined,
): number | null {
  const expected = row?.expected;
  if (expected?.switchable && finite(expected.usdPerHour) && expected.usdPerHour >= 0)
    return expected.usdPerHour;
  const next = row?.incomeNext8h?.usdPerWarmHour;
  if (finite(next) && next >= 0) return next;
  const earned = row?.observed?.usdPerWarmHour;
  const hours = row?.observed?.warmHours ?? 0;
  return finite(earned) && earned >= 0 && hours >= MIN_WARM_HOURS
    ? earned
    : null;
}

/** One estimate for the ticked models. Two or more: never the sum (each gets less work, the
 * base reward is lower; model-insights has no estimate for a set: solo only), so the best
 * single model's figure, labelled as an estimate for the set (SET_NOTE). */
export function setEstimate(values: readonly (number | null)[]): number | null {
  const known = values.filter((v): v is number => finite(v));
  if (!values.length || !known.length) return null;
  return values.length === 1 ? known[0] : Math.max(...known);
}

/** The estimates as the page holds them: the last answer's values, or after a failed read none
 * and `failed` (never a stale "≈ $x/h" kept after an error; 59.1). */
export type EstimateState = {
  values: ReadonlyMap<string, number | null> | null;
  failed: boolean;
  /** Where each value comes from (estimateSource); absent from an older caller. */
  sources?: ReadonlyMap<string, EstimateSource>;
};

/** A value's source: a ladder step (lib/estimate-source.ts) for the expected pay, 'forecast' for
 * the next-8-hour estimate, 'past' for what it earned here per warm hour; null: no value. */
export type EstimateSource = StepInput | 'forecast' | 'past' | null;

/** Which branch of modelEstimate priced the row. */
export function estimateSource(row: InsightRow | null | undefined): EstimateSource {
  const value = modelEstimate(row);
  if (value == null) return null;
  const e = row?.expected;
  if (e?.switchable && finite(e.usdPerHour) && e.usdPerHour === value)
    return {
      tier: e.tier,
      paid: e.tier === 'class' && e.basis?.source === 'shared',
      ownWeight: e.tier === 'own' && finite(e.basis?.ownWeight) ? e.basis!.ownWeight : null,
      ...(e.tier === 'class' && e.basis?.source === 'shared' && finite(e.basis?.macs) ? { macs: e.basis!.macs } : {}),
    };
  return finite(row?.incomeNext8h?.usdPerWarmHour) &&
    row!.incomeNext8h!.usdPerWarmHour === value
    ? 'forecast'
    : 'past';
}

/** "Your pay ●●●●", "List price ●●○○", "your forecast", "your past pay": a source in words, for
 * places that hold text only (a select's options, the menu bar). '' for none. */
export function sourceWords(source: EstimateSource | undefined): string {
  if (!source) return '';
  if (source === 'forecast') return 'your forecast';
  if (source === 'past') return 'your past pay';
  const bars = stepInfo(source).bars;
  return `${tagText(source)} ${'●'.repeat(bars)}${'○'.repeat(4 - bars)}`;
}

/** One model's source words from the state ('' for none, or a set). */
export const estimateSourceText = (state: EstimateState, id: string) =>
  state.failed ? '' : sourceWords(state.sources?.get(id));
export const NO_ESTIMATES: EstimateState = { values: null, failed: false };
export const ESTIMATE_UNAVAILABLE = 'estimate unavailable';

export function estimatesRead(rows: readonly InsightRow[]): EstimateState {
  return {
    values: new Map(rows.map((r) => [r.id, modelEstimate(r)])),
    sources: new Map(rows.map((r) => [r.id, estimateSource(r)])),
    failed: false,
  };
}
export const estimatesFailed = (): EstimateState => ({
  values: null,
  failed: true,
});

/** One model's or a set's words: ≈ $/h, "not enough data", "estimate unavailable" after a failed
 * read, '' while the first answer is on its way. */
export function estimateText(
  state: EstimateState,
  ids: readonly string[],
): string {
  if (state.failed) return ESTIMATE_UNAVAILABLE;
  if (!state.values || !ids.length) return '';
  return estimateLabel(
    setEstimate(ids.map((id) => state.values!.get(id) ?? null)),
  );
}

/** "≈14¢/h": a rate in cents per hour like every rate on Control (redesign spec §3, pass 2), in
 * the app's one cents rule (lib/model-pay.ts centsText; kept here: no runtime imports): whole
 * cents from 10¢, one decimal below, "<0.1¢" for a trace. */
export function estimateLabel(usd: number | null): string {
  if (usd == null) return 'not enough data';
  const c = usd * 100;
  const cents =
    c >= 9.95
      ? `${Math.round(c)}`
      : c >= 0.05
        ? c.toFixed(1)
        : c > 0
          ? '<0.1'
          : '0';
  return `≈${cents}¢/h`;
}

// ---- The Confirm request (native/mode_confirm.py) ----

export type ConfirmBody = Record<string, unknown> & {
  action: 'confirm-mode';
  requestId: string;
  mode: 'manual' | 'manager';
  expectedControl: string;
};

export function manualConfirmBody({
  preview,
  requestId,
  expectedControl,
  expectedProvider,
  expectedSession,
  verifyRuntime,
}: {
  preview: Preview;
  requestId: string;
  expectedControl: string;
  expectedProvider: string;
  expectedSession: string;
  verifyRuntime: boolean;
}): ConfirmBody {
  return {
    action: 'confirm-mode',
    requestId,
    mode: 'manual',
    expectedControl,
    expectedProvider,
    expectedSession,
    verifyRuntime,
    models: [...preview.picks],
    ...timedChoice(preview),
  };
}

export function managerConfirmBody({
  applied,
  preview,
  requestId,
  expectedControl,
  expectedProvider,
  firstPlan,
}: {
  applied: Applied;
  preview: Preview;
  requestId: string;
  expectedControl: string;
  expectedProvider?: string | null;
  /** The Manager's first plan (On takes its models and rules). */
  firstPlan?: { models: string[]; demandPolicy: Record<string, number> } | null;
}): ConfirmBody {
  const change = effectiveChange(applied, preview);
  const home = homeChoice(applied, preview);
  return {
    action: 'confirm-mode',
    requestId,
    mode: 'manager',
    expectedControl,
    ...(change ? { change } : {}),
    ...(home ? { home } : {}),
    ...(followChoice(applied, preview) ? { follow: true } : {}),
    ...(expectedProvider ? { expectedProvider } : {}),
    ...(firstPlan
      ? {
          models: [...firstPlan.models],
          demandPolicy: { ...firstPlan.demandPolicy },
        }
      : {}),
  };
}

/** Andrew, Nov 8: two or more ticked models run as a set, but Confirm asks first, so nobody
 * starts a pair while meaning to switch (Nov 7: Qwen stayed ticked while it served, Gemma 4 26B
 * 8-bit was ticked too, and the pair couldn't fit). The question, or null when Confirm needs no
 * check: one model, another mode, or the same set already running. `memory`: the set's
 * need and what's free (lib/manual-set-memory), for one more line when it won't fit. */
export function pairQuestion(
  applied: Applied,
  p: Preview,
  name: (id: string) => string,
  memory?: { requiredGB: number; freeGB: number | null; short: boolean } | null,
): { title: string; detail: string } | null {
  if (p.mode !== 'manual' || p.picks.length < 2) return null;
  if (applied.running && sameSet(p.picks, applied.serving)) return null;
  const n = p.picks.length;
  const title = `Run ${n === 2 ? 'both' : `all ${n}`} models together?`;
  const parts = [
    `${joined(p.picks, name)} will run at the same time on this Mac. To run just one, untick the others.`,
  ];
  if (memory?.short && memory.freeGB != null)
    parts.push(
      `They need about ${Math.round(memory.requiredGB)} GB and ${Math.round(memory.freeGB)} GB is free, so some may not load.`,
    );
  return { title, detail: parts.join(' ') };
}
