// Switch readout (1.61 G1): every model switch as six lights that fill in left to
// right, and the same six lights as the steady answer to "is a model ready?".
// native/switch_readout.py builds the payload and serves it as `switchReadout` in
// GET /api/model-control. Everything on screen that answers "is a model ready?"
// (the card, the Overview strip, the header light, the MODEL pill, the model lines,
// the Pulse run label) reads it, none keeps its own rule.
//
// The shape and the wording are pinned by native/switch_readout_golden.json: each
// snapshot there is a payload (`expected`) with the wording the approved mock shows
// for it (`ui`). Times are epoch seconds on the Mac's clock. A missing number is
// null, never 0 or NaN, and the screens hide what is null.

export const LIGHT_IDS = [
  'check',
  'restart',
  'load',
  'network',
  'test',
  'earn',
] as const;
export type LightId = (typeof LIGHT_IDS)[number];

/** The eleven rows behind the six lights, in display order (grouped by light:
 * Load sits before Network because that was the real order). `step` is the stall
 * report's numbering, shown as "Step n of 10"; `code` is the internal name shown
 * under "All steps". */
export const ROW_CATALOG = [
  {
    id: 'req',
    step: 0,
    light: 'check',
    label: 'Request taken',
    code: 'Optimizer.switch · manual-requested',
  },
  {
    id: 'pre',
    step: 1,
    light: 'check',
    label: 'Pick checked',
    code: 'preflight · switch-deferred',
  },
  {
    id: 'purge',
    step: 2,
    light: 'check',
    label: 'File cache cleared',
    code: 'purge_before_load · clear_file_cache',
  },
  {
    id: 'budget',
    step: 3,
    light: 'check',
    label: 'Restart limit allows it',
    code: 'guardian_check · guardian_budget',
  },
  {
    id: 'cmd',
    step: 4,
    light: 'restart',
    label: 'Darkbloom told to restart',
    code: 'command() · lifecycle drain',
  },
  {
    id: 'sess',
    step: 5,
    light: 'restart',
    label: 'New Darkbloom session',
    code: 'verify_started · started_at',
  },
  {
    id: 'load',
    step: 8,
    light: 'load',
    label: 'Model in memory',
    code: 'warm_models · last_model_load_error',
  },
  {
    id: 'trust',
    step: 6,
    light: 'network',
    label: 'Network accepts this Mac',
    code: 'trust.status = online',
  },
  {
    id: 'roster',
    step: 7,
    light: 'network',
    label: 'Network lists the model',
    code: 'roster_identity · roster match',
  },
  {
    id: 'decode',
    step: 9,
    light: 'test',
    label: 'Test answer decoded',
    code: 'perform_prewarm · decode proof',
  },
  {
    id: 'done',
    step: 10,
    light: 'earn',
    label: 'Switch recorded',
    code: 'opt_events switched · switch-probe',
  },
] as const satisfies readonly {
  id: string;
  step: number;
  light: LightId;
  label: string;
  code: string;
}[];
export type RowId = (typeof ROW_CATALOG)[number]['id'];
export const ROW_IDS = ROW_CATALOG.map((r) => r.id) as readonly RowId[];

/** pending: not checked yet (waiting its turn, or cannot be checked because an
 * earlier light failed); active: working; ok: done; held: held on purpose, nothing
 * changed; bad: failed; na: not needed right now. */
export type LightState = 'pending' | 'active' | 'ok' | 'held' | 'bad' | 'na';
export const LIGHT_STATES: readonly LightState[] = [
  'pending',
  'active',
  'ok',
  'held',
  'bad',
  'na',
];
/** A row adds warn (done with a caveat, e.g. the file cache step was skipped) and
 * stop (not reached because an earlier step failed). */
export type RowState = LightState | 'warn' | 'stop';
export const ROW_STATES: readonly RowState[] = [
  ...LIGHT_STATES,
  'warn',
  'stop',
];

/** The card kinds. switching/restoring run the six lights; held/failed/done/restored
 * end one; ready/notready/checking are the steady answer when nothing is switching. */
export type ReadoutKind =
  | 'switching'
  | 'held'
  | 'failed'
  | 'restoring'
  | 'done'
  | 'restored'
  | 'ready'
  | 'notready'
  | 'checking';
export const READOUT_KINDS: readonly ReadoutKind[] = [
  'switching',
  'held',
  'failed',
  'restoring',
  'done',
  'restored',
  'ready',
  'notready',
  'checking',
];
/** Who started the switch (native/optimizer.py switching_by). */
export type ReadoutBy = 'you' | 'manager' | 'optimizer' | 'bloomgauge';
const BY: readonly ReadoutBy[] = ['you', 'manager', 'optimizer', 'bloomgauge'];

export type ReadoutStage = {
  id: LightId;
  state: LightState;
  /** Done with a caveat: a row of this light said warn. Green with a small gold dot. */
  note: boolean;
  /** First row event of this light, epoch seconds. */
  since: number | null;
  /** Newest row event of this light, epoch seconds. */
  at: number | null;
  /** The short caption under the light ("Cleared to go", "+11.6 GB", "Until 6:04 PM",
   * "Not checked"), '' when there is none. */
  fact: string;
};
export type ReadoutRow = {
  id: RowId;
  step: number;
  state: RowState;
  at: number | null;
  detail: string;
};
export type ReadoutPrior = {
  model: string | null;
  stage: LightId | null;
  code: string | null;
  text: string;
};
export type ReadoutLogEntry = { at: number; title: string; text: string };

export type SwitchReadout = {
  kind: ReadoutKind;
  /** The Mac's clock when this payload was built. Elapsed time is computed against it
   * (see macNow), so a phone whose clock differs from the Mac's still reads right. */
  at: number;
  /** The switch request this belongs to (stays the same across a held retry and the
   * restore after a failed load); the card resets its open/selected state on a new id. */
  id: string | null;
  /** 1 for the first run of the six lights, 2 for the retry or the restore, ... */
  attempt: number;
  /** Model ids. For ready/notready/checking only `to` is set: the model reported on. */
  from: string | null;
  to: string | null;
  by: ReadoutBy | null;
  /** An optional short reason from the Manager ("GPT-OSS 20B is best paid here"). */
  byText: string | null;
  startedAt: number | null;
  /** When this run ended: done/restored (the Switch recorded row), failed (the failing
   * row), held (the row that held it). */
  endedAt: number | null;
  /** This Mac's usual time to ready for the model (switchEstimateSeconds). */
  estimateSeconds: number | null;
  /** done/restored only: the switch time ("Switched in 50.0 s"). */
  downtimeSeconds: number | null;
  /** held only: when the next try is allowed. */
  nextTryAt: number | null;
  /** notready only: the last second a model was ready. */
  lastReadyAt: number | null;
  /** ready only: since when the chain has passed ("Serving since 4:47 PM"). */
  readySince: number | null;
  /** A switch that starts while nothing is being counted: since when ("not earning since 5:25 PM"). */
  notEarningSince: number | null;
  /** Exactly six, in LIGHT_IDS order. */
  stages: ReadoutStage[];
  /** Exactly eleven, in ROW_CATALOG order. */
  rows: ReadoutRow[];
  /** The one line under the lights: the active row's short detail (about 45
   * characters at most) and "Step n of 10"; held and failed give the reason once. */
  now: { text: string; sub: string };
  /** restoring/restored: why the pick was abandoned ("did not load: 19.6 GB free,
   * needs 27.8 GB"). */
  prior: ReadoutPrior | null;
  /** What BloomGauge saw, oldest first (the Log view). */
  log: ReadoutLogEntry[];
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const num = (v: unknown) => (finite(v) ? v : null);
const str = (v: unknown) => (typeof v === 'string' ? v : '');
const strOrNull = (v: unknown) => (typeof v === 'string' && v ? v : null);
const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};

const LOG_MAX = 60;

/** The payload as the app reads it, or null when it is missing or malformed: the
 * screens then show nothing from the readout (a missing reading is never red or
 * green; the steady views say Checking). Strings are never undefined, numbers are
 * finite or null, and the lists always hold the six lights and eleven rows. */
export function readSwitchReadout(value: unknown): SwitchReadout | null {
  const v = obj(value);
  const kind = READOUT_KINDS.find((k) => k === v.kind);
  if (!kind || !finite(v.at)) return null;
  const lights = Array.isArray(v.stages) ? v.stages : [];
  const stages: ReadoutStage[] = [];
  for (const id of LIGHT_IDS) {
    const s = obj(lights.find((x) => obj(x).id === id));
    const state = LIGHT_STATES.find((k) => k === s.state);
    if (!state) return null;
    stages.push({
      id,
      state,
      note: s.note === true,
      since: num(s.since),
      at: num(s.at),
      fact: str(s.fact),
    });
  }
  const list = Array.isArray(v.rows) ? v.rows : [];
  const rows: ReadoutRow[] = [];
  for (const r of ROW_CATALOG) {
    const x = obj(list.find((y) => obj(y).id === r.id));
    const state = ROW_STATES.find((k) => k === x.state);
    if (!state) return null;
    rows.push({
      id: r.id,
      step: r.step,
      state,
      at: num(x.at),
      detail: str(x.detail),
    });
  }
  const now = obj(v.now);
  const prior = obj(v.prior);
  const log: ReadoutLogEntry[] = [];
  if (Array.isArray(v.log)) {
    for (const e of v.log) {
      const x = obj(e);
      if (finite(x.at) && typeof x.title === 'string' && x.title) {
        log.push({ at: x.at, title: x.title, text: str(x.text) });
      }
    }
    log.splice(0, Math.max(0, log.length - LOG_MAX));
  }
  return {
    kind,
    at: v.at,
    id: strOrNull(v.id),
    attempt: finite(v.attempt) && v.attempt >= 1 ? Math.floor(v.attempt) : 1,
    from: strOrNull(v.from),
    to: strOrNull(v.to),
    by: BY.find((k) => k === v.by) ?? null,
    byText: strOrNull(v.byText),
    startedAt: num(v.startedAt),
    endedAt: num(v.endedAt),
    estimateSeconds:
      finite(v.estimateSeconds) && v.estimateSeconds > 0
        ? v.estimateSeconds
        : null,
    downtimeSeconds:
      finite(v.downtimeSeconds) && v.downtimeSeconds > 0
        ? v.downtimeSeconds
        : null,
    nextTryAt: num(v.nextTryAt),
    lastReadyAt: num(v.lastReadyAt),
    readySince: num(v.readySince),
    notEarningSince: num(v.notEarningSince),
    stages,
    rows,
    now: { text: str(now.text), sub: str(now.sub) },
    prior: strOrNull(prior.text)
      ? {
          model: strOrNull(prior.model),
          stage: LIGHT_IDS.find((k) => k === prior.stage) ?? null,
          code: strOrNull(prior.code),
          text: str(prior.text),
        }
      : null,
    log,
  };
}

/** Steady kinds: nothing is switching. The Restart light is called Darkbloom, an
 * empty circle reads "Not checked", and no timers run. */
export const isSteady = (kind: ReadoutKind) =>
  kind === 'ready' || kind === 'notready' || kind === 'checking';
/** The lights are filling in: a switch, or the going back after a failed load. */
export const isLive = (kind: ReadoutKind) =>
  kind === 'switching' || kind === 'restoring';

const LIGHT_NAMES: Record<LightId, string> = {
  check: 'Check',
  restart: 'Restart',
  // "Loading", not "Load" (DESIGN.md §6): Load is the network's demand on Analysis and Rules.
  load: 'Loading',
  network: 'Network',
  test: 'Test',
  earn: 'Earn',
};
export function lightName(id: LightId, kind: ReadoutKind) {
  return id === 'restart' && isSteady(kind) ? 'Darkbloom' : LIGHT_NAMES[id];
}

/** The word for a light's state (the aria-label's second half, the steps list head). */
export function stateWord(state: LightState, kind: ReadoutKind) {
  if (state === 'pending') return isSteady(kind) ? 'not checked' : 'waiting';
  if (state === 'active') return 'working';
  if (state === 'ok') return 'done';
  if (state === 'held') return 'held';
  if (state === 'bad') return 'failed';
  return 'not needed';
}

export type ReadoutTone = 'ok' | 'work' | 'hold' | 'bad' | 'idle';
const CHIPS: Record<ReadoutKind, { chip: string; tone: ReadoutTone }> = {
  switching: { chip: 'Switching', tone: 'work' },
  restoring: { chip: 'Going back', tone: 'work' },
  held: { chip: 'Waiting', tone: 'hold' },
  failed: { chip: 'Could not switch', tone: 'bad' },
  done: { chip: 'Ready', tone: 'ok' },
  restored: { chip: 'Back', tone: 'ok' },
  ready: { chip: 'Ready', tone: 'ok' },
  checking: { chip: 'Checking', tone: 'idle' },
  notready: { chip: 'Not ready', tone: 'bad' },
};
/** The card's chip word and colour tone. */
export const kindChip = (kind: ReadoutKind) => CHIPS[kind];

const stateOf = (r: SwitchReadout, id: LightId) =>
  r.stages.find((s) => s.id === id)?.state;

/** The header light (lib/bloom-status.ts reads this): Ready, Switching, Checking or
 * Not ready. Held is Ready: nothing changed and the old model keeps serving. */
export function headerLight(r: SwitchReadout): {
  tone: ReadoutTone;
  text: string;
} {
  if (isLive(r.kind)) return { tone: 'work', text: 'Switching' };
  if (r.kind === 'checking') return { tone: 'idle', text: 'Checking' };
  if (r.kind === 'failed' || r.kind === 'notready') {
    return { tone: 'bad', text: 'Not ready' };
  }
  return { tone: 'ok', text: 'Ready' };
}

/** The MODEL pill: Serving needs the model in memory (the Load light is not red). */
export function modelPill(r: SwitchReadout): {
  tone: ReadoutTone;
  text: string;
} {
  if (isLive(r.kind)) return { tone: 'work', text: 'Switching' };
  if (r.kind === 'checking') return { tone: 'idle', text: 'Checking' };
  if (r.kind === 'failed' || r.kind === 'notready') {
    return {
      tone: 'bad',
      text: stateOf(r, 'load') === 'bad' ? 'Not loaded' : 'Not ready',
    };
  }
  return { tone: 'ok', text: 'Serving' };
}

/** The light the card talks about when none is picked: the first red, else gold,
 * else working, else the last green, else Check. */
export function focusLight(r: SwitchReadout): LightId {
  const by = (s: LightState) => r.stages.find((x) => x.state === s);
  const found = by('bad') ?? by('held') ?? by('active');
  if (found) return found.id;
  const oks = r.stages.filter((x) => x.state === 'ok');
  return oks.length ? oks[oks.length - 1].id : 'check';
}

/** "Now" on the Mac's clock: the payload's time plus the seconds since it arrived
 * here, so elapsed times never depend on this device's own clock being right. */
export function macNow(r: SwitchReadout, receivedAtMs: number, nowMs: number) {
  return r.at + Math.max(0, (nowMs - receivedAtMs) / 1000);
}

/** 0:20, 14:56. Never negative. */
export function mmss(seconds: number) {
  const s = Math.max(0, Math.floor(seconds + 1e-6));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** 4:46 PM, or 4:46:48 PM with seconds. `timeZone` is for tests; the app leaves it. */
export function clockText(
  epochSeconds: number,
  withSeconds = false,
  timeZone?: string,
) {
  return new Date(Math.floor(epochSeconds + 1e-6) * 1000)
    .toLocaleTimeString('en-US', {
      hour: 'numeric',
      minute: '2-digit',
      second: withSeconds ? '2-digit' : undefined,
      timeZone,
    })
    .replace(/ /g, ' ');
}
