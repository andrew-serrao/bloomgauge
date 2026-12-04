// Control → Manager Switching Rules (beta 52; work/beta52/switch-rules-plan.md, Andrew Oct 3): per model,
// "switch to it when its network demand reaches X for H minutes, come back below Y". The engine
// (native/switch_rules.py, GET/POST /api/switch-rules) decides on demand only; this file is the
// page's side and is pure (node-tested in switch-rules.test.mjs): it reads the API defensively,
// draws each model's pay curve from the loaded-only network estimates (lib/network-estimate.ts
// levelRowFor), prices a round trip the way excursions.switch_cost does, and replays the last 7
// days of demand (GET /api/switch-rules/week) through a setup so the page can say what it would
// have earned. Every $ here is an estimate the page labels as one; none of it reaches the engine.
//
// API the page reads (the plan's contract; an older backend has no such endpoint, and the page
// then says switch rules need a newer BloomGauge on the Mac). Unknown or missing fields fall back
// to safe values; only a reply that isn't an object with `available` is unreadable.
//   GET /api/switch-rules → {
//     available: boolean, reason: null | 'off' | 'autopilot' | 'many-models' | 'legacy' | 'pinned'
//       | 'trial' | 'setup-preview' | 'unavailable',
//     mode: 'off' | 'custom' (beta 58; older builds: 'both' | 'mine' | 'manager', read as below),
//     home: model | null, defaults: the Manager's rules (same shape as rules),
//     managerHome: model | null (the Manager's home now), revision: int, savedAt, source,
//     canManage: boolean, remote: boolean,
//     rules: {<model>: {allowed, switchAt, backBelow, holdMinutes}},
//     models: [{id, name?, downloaded, available, why, inHomePair, pressureNow, pressureAt, usual,
//       usualScope, why (a code) + whyText (its words),
//       state ('idle' | 'building' | 'armed' | 'away' | 'blocked' | 'off'), stateText?,
//       managerPoint: {switchAt, backBelow, active (the spike lane runs in this build)} | null,
//       cost: {firstJobSeconds, firstJobSource, firstJobCount, rampMinutes, failureChance,
//         failureWhy, tails?: {busy, quiet}}}]  (or an object keyed by model id),
//     costInputs: {tails: {busy, quiet}, tailsSource, busyFrom, homeFirstJobSeconds,
//       homeRampMinutes, homeFailureChance, floorUsdPerMonth, epochsLost, darkMinutes,
//       switchCount, since},
//     budget: {voluntaryPerDay, perHour, usedToday},
//     policy: {minRunMinutes, maxSwitchesPerDay, confirmationMinutes},
//     trip: {model, startedAt, switchAt, backBelow, holdMinutes, home, endReason, endCode} | null,
//     holds: {<model>: until}, managerLanes: {spike, starved} (lanes on in this build), at }
//   GET /api/switch-rules/week → {from, step: 600, models: {<model>: [pressure | null x 1008]},
//     own: {<model>: [[hour, paid USD, warm hours], …]} (this Mac's own hours; older builds: none)}
//   POST /api/switch-rules (X-Bloom-Action: switch-rules)
//     {action: 'save', expectedRevision, mode, home?, rules} → the view; 409 on a stale revision.
//   "Go back now": POST /api/optimizer/control {action: 'end-excursion', requestId}; the engine
//     then holds that rule for 60 minutes (BK Main decision 13).
import { durationText } from './duration-text';
import { levelRowFor, viewZoneTable, type Poll } from './network-estimate';
import { classLabel, type NetworkView } from './macs-like-yours';
import { modelLabel, rememberModelNames } from './model-label';
import {
  BAR_MAX,
  classRow,
  pressureText,
  shortKey,
  type ZoneLevels,
  type ZoneTable,
  type Zones,
} from './pay-zones';
import { timesUsual, vsHome } from './glossary';

export const SWITCH_RULES_PATH = '/api/switch-rules';
export const SWITCH_RULES_WEEK_PATH = '/api/switch-rules/week';
export const SWITCH_RULES_ACTION = 'switch-rules';

/** The demand grid the sliders move on: requests per warm Mac. */
export const STEPS = [
  0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.75, 0.9, 1, 1.2, 1.4, 1.6, 1.8, 2,
  2.5, 3, 3.5, 4,
] as const;
/** Hold choices in minutes (BK Main decision 1: no 5 min, two 5-minute windows is the minimum). */
export const HOLDS = [10, 15, 20, 30, 60] as const;
export const DEFAULT_HOLD = 20;
export const MAX_RULES = 16;
/** The Manager's final check on top of the hold (decision 2). */
export const CONFIRMATION_MINUTES = 5;
/** "Go back now" pauses that rule this long (decision 13). */
export const GO_BACK_PAUSE_MINUTES = 60;
/** A rule's back-below check starts this long after the model is warm (the engine's ramp). */
export const BACK_RAMP_MINUTES = 10;
export const WEEK_STEP = 600;
export const WEEK_WINDOWS = 7 * 144;
/** At or above this demand the wait for a first paid job uses the busy tail (first_request). */
export const BUSY_FROM = 0.5;
export const EPOCHS_PER_MONTH = 30 * 288;
/** Guardian's restart budget leaves about this many trips away a day (guardian_budget). */
export const TRIPS_PER_DAY = 4;
/** Until loaded_share lands (decision 9). */
export const UNADJUSTED = 'not yet adjusted for time unloaded';

/** The spike lane, which "Manager alone" approximates (decision 12; deleted in 58, managerPoint is never sent). */
export const MANAGER_APPROX = {
  payRatio: 2,
  usualRatio: 2,
  usualFloor: 0.05,
  windows: 2,
  exitPressure: 0.4,
  exitVsHome: 1.25,
  minStayMinutes: 30,
} as const;

/** Warnings' thresholds. */
export const PAYBACK_WARN_MINUTES = 60;
export const CLOSE_BACK_TRIPS = 8;
export const LARGE_FAILURE = 0.2;

/** Beta 58 (Andrew, Oct 8): 'off' (the default; his Autopilot pivot: switching is off by
 * default) applies no rules and the Manager runs Recommended alone, 'custom' the saved `rules`.
 * Standard ('manager', the Manager's default rules) went with the home model in 1.66: an older
 * Mac's 'manager' reads as Off. */
export type Mode = 'off' | 'custom';
export type Rule = {
  allowed: boolean;
  switchAt: number;
  backBelow: number;
  holdMinutes: number;
};
export type Rules = Record<string, Rule>;
export type LockReason =
  | 'off'
  | 'autopilot'
  | 'many-models'
  | 'legacy'
  | 'pinned'
  | 'trial'
  | 'setup-preview'
  /** The engine didn't start in this BloomGauge (switch_rules.unavailable). */
  | 'unavailable';
export type RuleState =
  | 'idle'
  | 'building'
  | 'armed'
  | 'away'
  | 'blocked'
  | 'off';
export type Tails = { busy: number; quiet: number };
export type ModelCost = {
  /** This Mac's median seconds from a switch to the first paid job (else the 5-minute default). */
  firstJobSeconds: number;
  /** 'own': this Mac's median; 'default': under 3 switches to it here. */
  firstJobSource: string | null;
  firstJobCount: number | null;
  rampMinutes: number;
  failureChance: number;
  failureWhy: string | null;
  /** The model's own first-job tails by demand band, when the engine has them. */
  tails: Tails | null;
};
export type RuleModel = {
  id: string;
  name: string | null;
  downloaded: boolean;
  available: boolean;
  /** Why it can't or doesn't switch now, in words (the engine's whyText), else its code. */
  why: string | null;
  /** The engine's short code ('not downloaded', 'home', 'below', …). */
  whyCode: string | null;
  inHomePair: boolean;
  pressureNow: number | null;
  pressureAt: number | null;
  usual: number | null;
  usualScope: string | null;
  state: RuleState | null;
  stateText: string | null;
  managerPoint: ManagerPoint | null;
  cost: ModelCost;
};
/** Where the Manager's demand-spike lane would switch to a model; `active` false: the lane
 * doesn't run in this build (deleted in 58: always false), null: not said. */
export type ManagerPoint = {
  switchAt: number;
  backBelow: number;
  active: boolean | null;
};
export type CostInputs = {
  tails: Tails;
  tailsSource: string | null;
  busyFrom: number;
  homeFirstJobSeconds: number;
  /** 'own': this Mac's median for home; else a default. */
  homeFirstJobSource: string | null;
  homeRampMinutes: number;
  homeFailureChance: number;
  floorUsdPerMonth: number;
  epochsLost: number;
  darkMinutes: number;
  /** This Mac's switches behind the figures, and since when. */
  switchCount: number | null;
  since: number | null;
};
export type Trip = {
  model: string;
  startedAt: number | null;
  switchAt: number | null;
  backBelow: number | null;
  holdMinutes: number | null;
  /** 'pay': Standard's pay-now test moved it (no points); 'load': a load rule did. */
  test: 'pay' | 'load';
  home: string | null;
  /** Set once the trip is ending (back below, Go back now, …): it is on its way home. */
  endReason: string | null;
  endCode: string | null;
};
export type SwitchRulesView = {
  available: boolean;
  reason: LockReason | null;
  mode: Mode;
  home: string | null;
  managerHome: string | null;
  revision: number;
  savedAt: number | null;
  source: string | null;
  canManage: boolean;
  remote: boolean;
  rules: Rules;
  /** The Manager's default rules (the engine's MANAGER_DEFAULTS). */
  defaults: Rules;
  models: RuleModel[];
  costInputs: CostInputs;
  budget: {
    voluntaryPerDay: number;
    perHour: number | null;
    usedToday: number | null;
  };
  policy: {
    minRunMinutes: number;
    maxSwitchesPerDay: number;
    confirmationMinutes: number;
  };
  trip: Trip | null;
  holds: Record<string, number>;
  /** The Manager's own lanes this build runs (null: not said). The demand-spike lane is off in
   * release builds (deleted in 58: always false). */
  managerLanes: { spike: boolean | null; starved: boolean | null } | null;
  at: number | null;
};
export type WeekSeries = {
  from: number;
  step: number;
  models: Record<string, (number | null)[]>;
  /** This Mac's own warm hours in the week: [hour start, paid USD, warm hours]. */
  own: Record<string, [number, number, number][]>;
};

// -- Reading the API ------------------------------------------------------------------------

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown, limit = 400): v is string =>
  typeof v === 'string' && v.trim().length > 0 && v.length <= limit;
const num = (v: unknown, min = -Infinity, max = Infinity): number | null =>
  finite(v) && v >= min && v <= max ? v : null;
const str = (v: unknown, limit = 400): string | null =>
  text(v, limit) ? v : null;
/** The first of several spellings that is present (camelCase first, then snake_case). */
const pick = (o: Record<string, unknown>, ...keys: string[]) => {
  for (const k of keys) if (o[k] !== undefined) return o[k];
  return undefined;
};
const MODEL_ID = /^[\w.@:/+-]{1,160}$/;

export const DEFAULT_COST: ModelCost = {
  firstJobSeconds: 300,
  firstJobSource: 'default',
  firstJobCount: null,
  rampMinutes: 5,
  failureChance: 0.047,
  failureWhy: null,
  tails: null,
};
export const DEFAULT_COST_INPUTS: CostInputs = {
  tails: { busy: 225, quiet: 375 },
  tailsSource: null,
  busyFrom: BUSY_FROM,
  homeFirstJobSeconds: 300,
  homeFirstJobSource: null,
  homeRampMinutes: 5,
  homeFailureChance: 0.01,
  floorUsdPerMonth: 16,
  epochsLost: 1,
  darkMinutes: 9,
  switchCount: null,
  since: null,
};
const REASONS: readonly LockReason[] = [
  'off',
  'autopilot',
  'many-models',
  'legacy',
  'pinned',
  'trial',
  'setup-preview',
  'unavailable',
];
const STATES: readonly RuleState[] = [
  'idle',
  'building',
  'armed',
  'away',
  'blocked',
  'off',
];

/** The nearest step on the grid (STEPS) to a demand level. */
export function stepIndex(p: number): number {
  let best = 0;
  for (let i = 1; i < STEPS.length; i++)
    if (Math.abs(STEPS[i] - p) < Math.abs(STEPS[best] - p)) best = i;
  return best;
}
/** The smallest step at or above `p` (the last one past the grid). */
export function stepAtLeast(p: number): number {
  for (let i = 0; i < STEPS.length; i++) if (STEPS[i] >= p - 1e-9) return i;
  return STEPS.length - 1;
}
const snap = (p: number) => STEPS[stepIndex(p)];

function readTails(v: unknown): Tails | null {
  if (!record(v)) return null;
  const busy = num(v.busy, 0, 7200),
    quiet = num(v.quiet, 0, 7200);
  return busy != null && quiet != null ? { busy, quiet } : null;
}

/** One saved rule, snapped to the grid with backBelow <= switchAt; null when unusable. */
export function readRule(v: unknown): Rule | null {
  if (!record(v)) return null;
  const at = num(pick(v, 'switchAt', 'switch_at'), 0.01, 100);
  if (at == null) return null;
  const switchAt = snap(at);
  const backRaw = num(pick(v, 'backBelow', 'back_below'), 0, 100);
  const backBelow = Math.min(
    switchAt,
    backRaw == null ? STEPS[stepAtLeast(switchAt * 0.7)] : snap(backRaw),
  );
  const hold = num(pick(v, 'holdMinutes', 'hold_minutes'));
  return {
    allowed: pick(v, 'allowed') === true,
    switchAt,
    backBelow,
    holdMinutes: (HOLDS as readonly number[]).includes(hold ?? -1)
      ? (hold as number)
      : DEFAULT_HOLD,
  };
}

function readRules(v: unknown): Rules {
  const out: Rules = {};
  if (!record(v)) return out;
  for (const [id, raw] of Object.entries(v)) {
    if (!MODEL_ID.test(id)) continue;
    const rule = readRule(raw);
    if (rule) out[id] = rule;
  }
  return out;
}

function readCost(v: unknown): ModelCost {
  if (!record(v)) return { ...DEFAULT_COST };
  return {
    firstJobSeconds:
      num(pick(v, 'firstJobSeconds', 'first_job_seconds'), 0, 7200) ??
      DEFAULT_COST.firstJobSeconds,
    firstJobSource: str(pick(v, 'firstJobSource', 'first_job_source'), 80),
    firstJobCount: num(pick(v, 'firstJobCount', 'first_job_count'), 0),
    rampMinutes:
      num(pick(v, 'rampMinutes', 'ramp_minutes'), 0, 120) ??
      DEFAULT_COST.rampMinutes,
    failureChance:
      num(pick(v, 'failureChance', 'failure_chance'), 0, 1) ??
      DEFAULT_COST.failureChance,
    failureWhy: str(pick(v, 'failureWhy', 'failure_why')),
    tails: readTails(v.tails),
  };
}

function readModel(id: string, v: Record<string, unknown>): RuleModel {
  const point = pick(v, 'managerPoint', 'manager_point');
  const state = pick(v, 'state');
  const switchAt = record(point)
    ? num(pick(point, 'switchAt', 'switch_at'), 0.01, 100)
    : null;
  const backBelow = record(point)
    ? num(pick(point, 'backBelow', 'back_below'), 0, 100)
    : null;
  return {
    id,
    name: str(v.name, 120),
    // Missing: assume it can be offered and let the engine say why not.
    downloaded: v.downloaded !== false,
    available: v.available !== false,
    why: str(pick(v, 'whyText', 'why_text')) ?? str(v.why),
    whyCode: str(v.why, 80),
    inHomePair: pick(v, 'inHomePair', 'in_home_pair') === true,
    pressureNow: num(pick(v, 'pressureNow', 'pressure_now'), 0, 1000),
    pressureAt: num(pick(v, 'pressureAt', 'pressureNowAt', 'pressure_at')),
    usual: num(v.usual, 0, 1000),
    usualScope: str(pick(v, 'usualScope', 'usualBasis', 'usual_scope'), 40),
    state: STATES.includes(state as RuleState) ? (state as RuleState) : null,
    stateText: str(pick(v, 'stateText', 'state_text')),
    managerPoint:
      switchAt != null
        ? {
            switchAt: snap(switchAt),
            backBelow: Math.min(
              snap(switchAt),
              backBelow != null
                ? snap(backBelow)
                : STEPS[stepAtLeast(snap(switchAt) * 0.7)],
            ),
            active:
              record(point) && typeof point.active === 'boolean'
                ? point.active
                : null,
          }
        : null,
    cost: readCost(pick(v, 'cost', 'costParts', 'cost_parts')),
  };
}

function readModels(v: unknown): RuleModel[] {
  const entries: [string, Record<string, unknown>][] = Array.isArray(v)
    ? v.flatMap((m) =>
        record(m) && typeof m.id === 'string' ? [[m.id, m] as const] : [],
      )
    : record(v)
      ? Object.entries(v).flatMap(([id, m]) =>
          record(m) ? [[id, m] as const] : [],
        )
      : [];
  const seen = new Set<string>();
  const out: RuleModel[] = [];
  for (const [id, m] of entries) {
    if (!MODEL_ID.test(id) || seen.has(id)) continue;
    seen.add(id);
    out.push(readModel(id, m));
  }
  return out;
}

function readCostInputs(v: unknown): CostInputs {
  const d = DEFAULT_COST_INPUTS;
  if (!record(v)) return { ...d };
  return {
    tails: readTails(v.tails) ?? d.tails,
    tailsSource: str(pick(v, 'tailsSource', 'tails_source'), 120),
    busyFrom: num(pick(v, 'busyFrom', 'busy_from'), 0, 100) ?? d.busyFrom,
    homeFirstJobSeconds:
      num(pick(v, 'homeFirstJobSeconds', 'home_first_job_seconds'), 0, 7200) ??
      d.homeFirstJobSeconds,
    homeFirstJobSource: str(
      pick(v, 'homeFirstJobSource', 'home_first_job_source'),
      40,
    ),
    homeRampMinutes:
      num(pick(v, 'homeRampMinutes', 'home_ramp_minutes'), 0, 120) ??
      d.homeRampMinutes,
    homeFailureChance:
      num(pick(v, 'homeFailureChance', 'home_failure_chance'), 0, 1) ??
      d.homeFailureChance,
    floorUsdPerMonth:
      num(pick(v, 'floorUsdPerMonth', 'floor_usd_per_month'), 0, 1000) ??
      d.floorUsdPerMonth,
    epochsLost:
      num(pick(v, 'epochsLost', 'epochs_lost'), 0, 100) ?? d.epochsLost,
    darkMinutes:
      num(pick(v, 'darkMinutes', 'dark_minutes'), 0, 600) ?? d.darkMinutes,
    switchCount: num(pick(v, 'switchCount', 'switch_count'), 0),
    since: num(v.since),
  };
}

function readTrip(v: unknown): Trip | null {
  if (!record(v) || !text(v.model, 160)) return null;
  return {
    model: v.model,
    startedAt: num(pick(v, 'startedAt', 'started_at')),
    switchAt: num(pick(v, 'switchAt', 'switch_at'), 0),
    backBelow: num(pick(v, 'backBelow', 'back_below'), 0),
    holdMinutes: num(pick(v, 'holdMinutes', 'hold_minutes'), 0),
    test: v.test === 'pay' ? 'pay' : 'load',
    home: str(v.home, 160) ?? str(v.from, 160),
    endReason: str(pick(v, 'endReason', 'end_reason')),
    endCode: str(pick(v, 'endCode', 'end_code'), 80),
  };
}

/** The trip is already on its way home: no "Go back now". */
export const tripEnding = (trip: Trip | null) =>
  !!trip && (trip.endReason != null || trip.endCode != null);

/** The mode; an older Mac's 'mine' or 'both' with rules is Custom rules, else off (Standard,
 * 'manager', too). */
function readMode(mode: unknown, rules: unknown): Mode {
  if (mode === 'off' || mode === 'custom') return mode;
  if (mode === 'mine') return 'custom';
  return mode === 'both' && record(rules) && Object.keys(rules).length > 0
    ? 'custom'
    : 'off';
}

/** GET (and POST) /api/switch-rules, read defensively; null: not a switch-rules reply at all. */
export function readSwitchRules(value: unknown): SwitchRulesView | null {
  if (!record(value) || typeof value.available !== 'boolean') return null;
  const v = value;
  const budget = record(v.budget) ? v.budget : {};
  const policy = record(v.policy) ? v.policy : {};
  const holds: Record<string, number> = {};
  if (record(v.holds))
    for (const [id, until] of Object.entries(v.holds))
      if (MODEL_ID.test(id) && finite(until)) holds[id] = until;
  const revision = num(v.revision, 0);
  return {
    available: v.available === true,
    reason: REASONS.includes(v.reason as LockReason)
      ? (v.reason as LockReason)
      : null,
    mode: readMode(v.mode, v.rules),
    home: str(v.home, 160),
    managerHome: str(pick(v, 'managerHome', 'manager_home'), 160),
    revision: revision != null ? Math.floor(revision) : 0,
    savedAt: num(pick(v, 'savedAt', 'saved_at')),
    source: str(v.source, 20),
    canManage: v.canManage !== false,
    remote: v.remote === true,
    rules: readRules(v.rules),
    defaults: readRules(v.defaults),
    models: readModels(v.models),
    costInputs: readCostInputs(pick(v, 'costInputs', 'cost')),
    budget: {
      voluntaryPerDay:
        num(pick(budget, 'voluntaryPerDay', 'voluntary_per_day'), 0, 48) ??
        TRIPS_PER_DAY,
      perHour: num(pick(budget, 'perHour', 'per_hour'), 0, 48),
      usedToday: num(pick(budget, 'usedToday', 'used_today'), 0),
    },
    policy: {
      minRunMinutes:
        num(pick(policy, 'minRunMinutes', 'min_run_minutes'), 0, 1440) ?? 30,
      maxSwitchesPerDay:
        num(pick(policy, 'maxSwitchesPerDay', 'max_switches_per_day'), 1, 96) ??
        12,
      confirmationMinutes:
        num(
          pick(policy, 'confirmationMinutes', 'confirmation_minutes'),
          0,
          120,
        ) ?? CONFIRMATION_MINUTES,
    },
    trip: readTrip(v.trip),
    holds,
    managerLanes: record(pick(v, 'managerLanes', 'manager_lanes'))
      ? (() => {
          const l = pick(v, 'managerLanes', 'manager_lanes') as Record<
            string,
            unknown
          >;
          return {
            spike: typeof l.spike === 'boolean' ? l.spike : null,
            starved: typeof l.starved === 'boolean' ? l.starved : null,
          };
        })()
      : null,
    at: num(v.at),
  };
}

/** Whether the Manager's demand-spike lane runs in this build: managerLanes.spike, else any
 * Manager's point that says so; unknown counts as off, so the page never shows Manager trips
 * that can't happen (BK Main, Oct 3: the lane is off in release builds). */
export function spikeLane(view: SwitchRulesView | null): boolean {
  if (!view) return false;
  if (view.managerLanes?.spike != null) return view.managerLanes.spike;
  return view.models.some((m) => m.managerPoint?.active === true);
}

/** GET /api/switch-rules/week; null when unusable. A malformed model's row is left out. */
export function readSwitchRulesWeek(value: unknown): WeekSeries | null {
  if (!record(value) || !finite(value.from) || !record(value.models))
    return null;
  const step =
    finite(value.step) && value.step >= 60 && value.step <= 3600
      ? value.step
      : WEEK_STEP;
  const models: WeekSeries['models'] = {};
  for (const [id, row] of Object.entries(value.models)) {
    if (!MODEL_ID.test(id) || !Array.isArray(row) || row.length > 4 * 2016)
      continue;
    models[id] = row.map((p) => (finite(p) && p >= 0 ? p : null));
  }
  const own: WeekSeries['own'] = {};
  for (const [id, rows] of Object.entries(record(value.own) ? value.own : {})) {
    if (!MODEL_ID.test(id) || !Array.isArray(rows) || rows.length > 24 * 8)
      continue;
    const ok = rows.filter(
      (r): r is [number, number, number] =>
        Array.isArray(r) &&
        finite(r[0]) &&
        finite(r[1]) &&
        r[1] >= 0 &&
        finite(r[2]) &&
        r[2] > 0 &&
        r[2] <= 1.001,
    );
    if (ok.length) own[id] = ok.map((r) => [r[0], r[1], r[2]]);
  }
  return { from: value.from, step, models, own };
}

// -- Editing ---------------------------------------------------------------------------------

/** A model's starting rule: the Manager's own point when it has one, else where its pay crosses
 * home's usual (a step above, and back at 70%), else 1; off until the person turns it on. */
export function defaultRule(
  model: Pick<RuleModel, 'managerPoint'> | null,
  crossing: number | null = null,
): Rule {
  if (model?.managerPoint)
    return {
      allowed: false,
      switchAt: model.managerPoint.switchAt,
      backBelow: model.managerPoint.backBelow,
      holdMinutes: DEFAULT_HOLD,
    };
  const switchAt = crossing != null ? STEPS[stepAtLeast(crossing)] : 1;
  return {
    allowed: false,
    switchAt,
    backBelow: Math.min(switchAt, STEPS[stepAtLeast(switchAt * 0.7)]),
    holdMinutes: DEFAULT_HOLD,
  };
}

/** A change to one rule, kept on the grid with backBelow <= switchAt. */
export function editRule(rule: Rule, patch: Partial<Rule>): Rule {
  const next = { ...rule, ...patch };
  next.switchAt = snap(next.switchAt);
  next.backBelow = Math.min(next.switchAt, snap(next.backBelow));
  if (!(HOLDS as readonly number[]).includes(next.holdMinutes))
    next.holdMinutes = DEFAULT_HOLD;
  return next;
}

export type Draft = { mode: Mode; home: string | null; rules: Rules };

/** The saved setup as a draft to edit. */
export function draftOf(view: SwitchRulesView): Draft {
  return { mode: view.mode, home: view.home, rules: { ...view.rules } };
}

export const sameRule = (a: Rule | undefined, b: Rule | undefined) =>
  !!a &&
  !!b &&
  a.allowed === b.allowed &&
  a.switchAt === b.switchAt &&
  a.backBelow === b.backBelow &&
  a.holdMinutes === b.holdMinutes;

/** Whether a draft differs from what's saved. */
export function draftChanged(view: SwitchRulesView, draft: Draft): boolean {
  if (draft.mode !== view.mode) return true;
  const ids = new Set([
    ...Object.keys(view.rules),
    ...Object.keys(draft.rules),
  ]);
  for (const id of ids) {
    const a = view.rules[id],
      b = draft.rules[id];
    if (!a && b && !b.allowed) continue; // an untouched default
    if (!sameRule(a, b)) return true;
  }
  return false;
}

export type SaveRequest = {
  action: 'save';
  expectedRevision: number;
  mode: Mode;
  home?: string;
  rules: Rules;
};

/** The draft's rules in save order (allowed first) and those past MAX_RULES, which a save
 * leaves out (the page says which). A rule for the home model is kept: the Manager's home can
 * move onto a ruled model, and the engine says why that rule waits ('home'). */
export function rulesToSave(draft: Draft): {
  kept: [string, Rule][];
  cut: string[];
} {
  const entries = Object.entries(draft.rules).sort(
    ([, a], [, b]) => Number(b.allowed) - Number(a.allowed),
  );
  return {
    kept: entries.slice(0, MAX_RULES),
    cut: entries.slice(MAX_RULES).map(([id]) => id),
  };
}

/** POST body: at most MAX_RULES rules, allowed ones first (rulesToSave). */
export function saveRequest(view: SwitchRulesView, draft: Draft): SaveRequest {
  const entries = rulesToSave(draft).kept;
  const body: SaveRequest = {
    action: 'save',
    expectedRevision: view.revision,
    mode: draft.mode,
    rules: Object.fromEntries(entries),
  };
  return body;
}

/** "Use the Manager's points": each model with a point of its own gets it, allowed, held 20 min. */
export function managerPoints(models: RuleModel[], rules: Rules): Rules {
  const out = { ...rules };
  for (const m of models)
    if (m.managerPoint && m.managerPoint.active !== false && !m.inHomePair)
      out[m.id] = {
        allowed: true,
        switchAt: m.managerPoint.switchAt,
        backBelow: m.managerPoint.backBelow,
        holdMinutes: DEFAULT_HOLD,
      };
  return out;
}

/** Whether a model can get a rule here, and if not, why (plain words). */
export function ruleBlocker(m: RuleModel, home: string | null): string | null {
  if (m.id === home) return 'The Manager runs this model.';
  if (m.inHomePair) return 'Already part of the pair the Manager runs.';
  if (!m.downloaded) return 'Not downloaded on this Mac.';
  if (!m.available)
    return m.why ? sentence(m.why) : 'Not available on this Mac right now.';
  return null;
}

/** The engine's clause ('it isn’t available to run now') as a sentence. */
export const sentence = (t: string) =>
  `${t.charAt(0).toUpperCase()}${t.slice(1)}${/[.!?]$/.test(t) ? '' : '.'}`;

// -- Pay curves -------------------------------------------------------------------------------

export type LoadedShare = {
  share: number;
  adjusted: boolean;
  label: string | null;
};

/** The share of time Macs with a model loaded can serve it (the hosted file's loaded_share,
 * per class; branch b52-loaded-only-pay sends it as view.loaded.share[class]). Read wherever an
 * older or newer backend puts it: per model (`loadedShare` / `loaded_share` on the model's row),
 * per class (view.loaded.share, view.loadedShare, view.loaded_share), or one number. Unknown: 1,
 * labelled "not yet adjusted for time unloaded" (BK Main decision 9). */
export function loadedShareFor(
  view: NetworkView | null | undefined,
  model: string,
  cls: string | null = view?.cell ?? null,
): LoadedShare {
  const valid = (x: unknown): x is number => finite(x) && x > 0 && x <= 1;
  const v = view as unknown as Record<string, unknown> | null | undefined;
  const row = Array.isArray(view?.models)
    ? (view.models.find((m) => m.id === model) as
        | Record<string, unknown>
        | undefined)
    : undefined;
  const perClass = (x: unknown) =>
    valid(x) ? x : record(x) && cls && valid(x[cls]) ? x[cls] : null;
  const share =
    perClass(row?.loadedShare) ??
    perClass(row?.loaded_share) ??
    (record(v?.loaded) ? perClass(v.loaded.share) : null) ??
    perClass(v?.loadedShare) ??
    perClass(v?.loaded_share);
  return share != null
    ? { share, adjusted: true, label: null }
    : { share: 1, adjusted: false, label: UNADJUSTED };
}

/** The loaded-share discount in plain words, wherever a discounted "switch to X pays $Y" figure
 * shows (the calculator, the curves view, the week summary). BK Strategy Lab asked for the
 * discount here and the Demand tab shows the loaded Macs' figures as they are, so the page says
 * why its figures are lower: "Adjusted for how often Macs like yours have it loaded (35% of the
 * time)". Several curves: "each model", with the range of shares. No share known: the existing
 * "Not yet adjusted for time unloaded". null without a curve. */
export function loadedNote(
  shares: (LoadedShare | null | undefined)[],
): string | null {
  const known = shares.filter((s): s is LoadedShare => !!s);
  if (!known.length) return null;
  const adjusted = known.filter((s) => s.adjusted);
  if (!adjusted.length)
    return `${UNADJUSTED.charAt(0).toUpperCase()}${UNADJUSTED.slice(1)}`;
  const pct = (s: LoadedShare) => Math.max(1, Math.round(s.share * 100));
  const lo = Math.min(...adjusted.map(pct)),
    hi = Math.max(...adjusted.map(pct));
  const it = known.length === 1 ? 'it' : 'each model';
  const range = lo === hi ? `${lo}%` : `${lo}–${hi}%`;
  return (
    `Adjusted for how often Macs like yours have ${it} loaded (${range} of the time)` +
    (adjusted.length < known.length ? `; others ${UNADJUSTED}` : '')
  );
}

export type PayCurve = {
  model: string;
  /** [demand, $/h] at each bin's middle, low to high. */
  points: [number, number][];
  /** Poll bins' middle half of 10-minute windows, by point (null: none). */
  ranges: ([number, number] | null)[];
  /** The highest demand with data: the line stops here. */
  top: number;
  who: 'like' | 'similar' | 'all';
  cls: string | null;
  from: 'network' | 'table' | 'poll';
  rough: boolean;
  share: LoadedShare;
};

/** A model's pay at each demand level: Macs with it loaded (levelRowFor: this class, then a
 * similar one scaled, then all Macs), list price, request pay only, times the loaded share. The
 * line stops at the last bin with data (an open last bin: 1.25x its low edge). classRows: another
 * class-row table in place of the card's (tests). */
export function curveFor(
  model: string,
  view: NetworkView | null,
  poll?: Poll,
  share?: LoadedShare,
  classRows?: ZoneTable,
): PayCurve | null {
  const row = levelRowFor(model, view, poll, classRows);
  if (!row || !row.bins.length) return null;
  const s = share ?? loadedShareFor(view, model, row.cls);
  const mid = (b: { low: number; high: number | null }) =>
    b.high == null ? b.low * 1.25 : (b.low + b.high) / 2;
  const bins = [...row.bins].sort((a, b) => a.low - b.low);
  const last = bins[bins.length - 1];
  return {
    model,
    points: bins.map((b) => [mid(b), b.usd * s.share]),
    ranges: bins.map((b) =>
      b.range ? [b.range[0] * s.share, b.range[1] * s.share] : null,
    ),
    top: Math.min(BAR_MAX, last.high ?? last.low * 1.25),
    who: row.who,
    cls: row.cls,
    from: row.from,
    rough: row.who !== 'like',
    share: s,
  };
}

function interp(points: [number, number][], p: number): number {
  if (p <= points[0][0]) return points[0][1];
  for (let i = 1; i < points.length; i++)
    if (p <= points[i][0]) {
      const [x0, y0] = points[i - 1],
        [x1, y1] = points[i];
      return y0 + ((y1 - y0) * (p - x0)) / (x1 - x0);
    }
  return points[points.length - 1][1];
}

/** $/h at a demand level; null beyond the model's data (no guesses). */
export function payAt(curve: PayCurve | null, p: number): number | null {
  if (!curve || !finite(p) || p < 0 || p > curve.top + 1e-9) return null;
  return interp(curve.points, p);
}
/** As payAt, but held at the highest level with data (the replay's conservative reading). */
export function payAtClamped(curve: PayCurve, p: number): number {
  return interp(curve.points, Math.min(Math.max(0, p), curve.top));
}
/** The pay range at a level from the poll bins' middle halves, when the curve has them. */
export function rangeAt(
  curve: PayCurve | null,
  p: number,
): [number, number] | null {
  if (!curve || p > curve.top + 1e-9) return null;
  const lo = curve.points.map((pt, i) => [pt[0], curve.ranges[i]?.[0]]);
  const hi = curve.points.map((pt, i) => [pt[0], curve.ranges[i]?.[1]]);
  if (lo.some(([, v]) => v == null)) return null;
  return [
    interp(lo as [number, number][], p),
    interp(hi as [number, number][], p),
  ];
}

/** The lowest demand (0.01 steps) where the curve pays at least `usd`; null: never in its data. */
export function crossing(curve: PayCurve | null, usd: number | null) {
  if (!curve || usd == null) return null;
  for (let i = 0; i <= Math.round(curve.top * 100); i++) {
    const p = i / 100;
    if (interp(curve.points, p) >= usd) return p;
  }
  return null;
}

/** Fair / Good / Great for the shared zone bar: the lowest Load where the curve pays each level
 * of the pay zones' one yardstick (lib/pay-zones.ts viewYardstick → yardstickLevels: this Mac's
 * own warm hours, all models, last 7 days; Gemma's usual at ½x / 1x / 2x until 24 of them), the
 * same $/h as Model demand and the Pulse (nightly check Oct 8: these were ½x / 1x / 2x home's
 * usual under the same words). null levels: no zones yet. */
export function curveZones(
  curve: PayCurve | null,
  levels: ZoneLevels | null,
): Zones {
  if (!curve || !levels)
    return {
      kind: 'none',
      fair: null,
      good: null,
      great: null,
      top: curve?.top ?? null,
      source: 'none',
      cell: null,
    };
  return {
    kind: 'zones',
    fair: crossing(curve, levels.fair),
    good: crossing(curve, levels.good),
    great: crossing(curve, levels.great),
    top: curve.top >= BAR_MAX ? null : curve.top,
    source: curve.who === 'like' ? 'class' : 'similar',
    cell: curve.cls,
    from: curve.from === 'network' ? 'network' : 'table',
  };
}

/** Which zone a demand level is in, on the same levels as curveZones. */
export function zoneNow(
  curve: PayCurve | null,
  levels: ZoneLevels | null,
  p: number | null,
): 'great' | 'good' | 'fair' | 'quiet' | 'low pay' | null {
  if (p == null || !curve || !levels) return null;
  const pay = payAt(curve, p) ?? payAtClamped(curve, p);
  if (pay >= levels.great) return 'great';
  if (pay >= levels.good) return 'good';
  if (pay >= levels.fair) return 'fair';
  return crossing(curve, levels.fair) == null ? 'low pay' : 'quiet';
}

export type HomeUsual = {
  usd: number;
  basis: 'week' | 'hour' | 'typical';
};

/** What home usually pays, the line every other model is compared with: its pay curve over
 * the last 7 days of its own demand (at least a day of readings), else at its usual demand at
 * this hour, else (Gemma) the class's typical Gemma $/h. Same basis as the curves: Macs with it
 * loaded, list price, request pay only, times the loaded share. */
export function homeUsual(
  curve: PayCurve | null,
  week: (number | null)[] | null | undefined,
  usualNow: number | null,
  view: NetworkView | null,
  home: string | null,
): HomeUsual | null {
  if (curve && week) {
    let sum = 0,
      n = 0;
    for (const p of week)
      if (p != null) {
        sum += payAtClamped(curve, p);
        n++;
      }
    if (n >= 144) return { usd: sum / n, basis: 'week' };
  }
  if (curve && usualNow != null)
    return { usd: payAtClamped(curve, usualNow), basis: 'hour' };
  if (home && shortKey(home) === 'gemma' && view?.status === 'ok') {
    const table = viewZoneTable(view);
    const found = classRow(view.cell, table);
    if (found)
      return {
        usd:
          table[found.cell].typical *
          (curve?.share.share ?? loadedShareFor(view, home).share),
        basis: 'typical',
      };
  }
  return null;
}

// -- Switch cost ------------------------------------------------------------------------------

export type CostBreakdown = {
  total: number;
  go: number;
  back: number;
  base: number;
  fail: number;
  goMinutes: number;
  backMinutes: number;
  band: 'busy' | 'quiet';
};

/** The round-trip cost of a rule's trip, as excursions.switch_cost (switch_cost_parts) prices it:
 * each leg loses its model's $/h from the switch to its first paid job (this Mac's median, else 5
 * min), the usual extra wait for the demand band and its warm-up; plus the base-reward periods a
 * restart loses, and a failed load's dark minutes. `pay` is the target's $/h at the switch point,
 * `homePay` home's. */
export function costFor(
  cost: ModelCost,
  inputs: CostInputs,
  at: {
    pay: number;
    homePay: number;
    pressure: number;
    homePressure: number | null;
  },
): CostBreakdown {
  const band: 'busy' | 'quiet' =
    at.pressure >= inputs.busyFrom ? 'busy' : 'quiet';
  const homeBand =
    at.homePressure != null && at.homePressure >= inputs.busyFrom
      ? 'busy'
      : 'quiet';
  const goMinutes =
    (cost.firstJobSeconds + (cost.tails ?? inputs.tails)[band]) / 60 +
    cost.rampMinutes;
  const backMinutes =
    (inputs.homeFirstJobSeconds + inputs.tails[homeBand]) / 60 +
    inputs.homeRampMinutes;
  const floor = inputs.floorUsdPerMonth;
  const go = (Math.max(0, at.pay) * goMinutes) / 60;
  const back = (Math.max(0, at.homePay) * backMinutes) / 60;
  const base = (2 * inputs.epochsLost * floor) / EPOCHS_PER_MONTH;
  const dark =
    (inputs.darkMinutes / 60) * (Math.max(0, at.homePay) + floor / 720);
  const fail = (cost.failureChance + inputs.homeFailureChance) * dark;
  return {
    total: go + back + base + fail,
    go,
    back,
    base,
    fail,
    goMinutes,
    backMinutes,
    band,
  };
}

/** Minutes at a gain of `gainPerHour` to earn back `costUsd`; null when it never does. */
export function paybackMinutes(costUsd: number, gainPerHour: number) {
  return gainPerHour > 0 ? Math.ceil((costUsd / gainPerHour) * 60) : null;
}

// -- Replay -------------------------------------------------------------------------------------

export type ReplayRule = {
  model: string;
  switchAt: number;
  backBelow: number;
  holdMinutes: number;
};
export type ReplayContext = {
  home: string;
  windows: number;
  step: number;
  values: Record<string, (number | null)[]>;
  /** $/h per window (demand carried forward over gaps; NaN before the first reading). */
  pay: Record<string, Float64Array>;
  /** The round trip's $ for a trip to `model` started at demand `p`, window i. */
  cost: (model: string, p: number, i: number) => number;
  confirmationMinutes: number;
  minRunMinutes: number;
  tripsPerDay: number;
  /** Day number of each window (local days), for the budget and the daily totals. */
  day: Int32Array;
  days: number;
  /** For the Manager's approximation: each model's usual demand at each window's hour. */
  usual: Record<string, Float64Array>;
  /** Models the Manager's spike lane may move to. */
  managerModels: string[];
};
export type ReplayResult = {
  /** The model on each window. */
  label: string[];
  /** $ earned in each window (pay / 6), before switch costs. */
  earned: Float64Array;
  /** A switch started in this window. */
  switched: Uint8Array;
  trips: number;
  ruleTrips: number;
  managerTrips: number;
  awayWindows: number;
  cost: number;
  total: number;
  /** $ per day, switch costs taken off the day they were paid. */
  byDay: number[];
  /** Trips started per day, and trips the daily budget refused. */
  tripsByDay: number[];
  refusedByDay: number[];
  /** Minutes of each trip away. */
  stays: number[];
};

const hourOfLocal = (at: number) => new Date(at * 1000).getHours();
const dayKeyLocal = (at: number) => new Date(at * 1000).toDateString();

/** Own hours a model needs before its curve is scaled to this Mac (backtest Oct 29: 3+). */
export const OWN_SCALE_HOURS = 3;
export type OwnScale = { scale: number; hours: number };

/** Each model's curve matched to this Mac (Andrew Oct 29: every readout on own + load + chip
 * group): what it was paid in its own warm hours this week over what the curve says at those
 * hours' demand (each hour's 10-minute windows, demand carried forward as in the replay). On
 * Oct 27-28 shared data this cut the hourly miss from 2.09x to 1.41x (1.76x to 1.50x priced from
 * earlier hours only); a model this Mac didn't run keeps its curve as it is. Display only. */
export function ownScales(
  week: WeekSeries,
  curves: Record<string, PayCurve | null>,
): Record<string, OwnScale> {
  const out: Record<string, OwnScale> = {};
  for (const [id, rows] of Object.entries(week.own ?? {})) {
    const curve = curves[id];
    const values = week.models[id];
    if (!curve || !values) continue;
    let paid = 0,
      expected = 0,
      hours = 0;
    for (const [at, usd, warm] of rows) {
      let sum = 0,
        n = 0,
        last: number | null = null;
      for (let i = 0; i < values.length; i++) {
        const t = week.from + i * week.step;
        if (t >= at + 3600) break;
        if (values[i] != null) last = values[i];
        if (t >= at && last != null) {
          sum += payAtClamped(curve, last);
          n++;
        }
      }
      if (!n) continue;
      paid += usd;
      expected += (sum / n) * warm;
      hours++;
    }
    if (hours >= OWN_SCALE_HOURS && expected > 0)
      out[id] = {
        scale: Math.min(20, Math.max(0.05, paid / expected)),
        hours,
      };
  }
  return out;
}

/** Everything a replay needs from the week, built once per curves/costs change. */
export function replayContext({
  home,
  week,
  curves,
  cost,
  policy,
  budget,
  managerModels = [],
  scales = {},
  hourOf = hourOfLocal,
  dayKey = dayKeyLocal,
}: {
  home: string;
  week: WeekSeries;
  curves: Record<string, PayCurve | null>;
  cost: (
    model: string,
    p: number,
    homePay: number,
    homeP: number | null,
  ) => number;
  policy: SwitchRulesView['policy'];
  budget: SwitchRulesView['budget'];
  managerModels?: string[];
  /** ownScales: a model's pay curve times this Mac's own scale. */
  scales?: Record<string, OwnScale>;
  hourOf?: (at: number) => number;
  dayKey?: (at: number) => string;
}): ReplayContext | null {
  const homeValues = week.models[home];
  if (!homeValues || !curves[home]) return null;
  const windows = Math.max(...Object.values(week.models).map((r) => r.length));
  const day = new Int32Array(windows);
  const keys = new Map<string, number>();
  const hours = new Int32Array(windows);
  for (let i = 0; i < windows; i++) {
    const at = week.from + i * week.step;
    const key = dayKey(at);
    if (!keys.has(key)) keys.set(key, keys.size);
    day[i] = keys.get(key)!;
    hours[i] = hourOf(at);
  }
  const values: ReplayContext['values'] = {};
  const pay: ReplayContext['pay'] = {};
  const usual: ReplayContext['usual'] = {};
  for (const [id, row] of Object.entries(week.models)) {
    const curve = curves[id];
    if (!curve) continue;
    values[id] = row;
    const out = new Float64Array(windows);
    const k = scales[id]?.scale ?? 1;
    let last: number | null = null;
    for (let i = 0; i < windows; i++) {
      const p = row[i] ?? null;
      if (p != null) last = p;
      out[i] = last == null ? NaN : payAtClamped(curve, last) * k;
    }
    pay[id] = out;
    // Usual at each hour of day: the median of that hour's readings this week (3+ of them).
    const byHour: number[][] = Array.from({ length: 24 }, () => []);
    for (let i = 0; i < windows; i++)
      if (row[i] != null) byHour[hours[i]].push(row[i] as number);
    const med = byHour.map((xs) => {
      if (xs.length < 3) return NaN;
      const s = [...xs].sort((a, b) => a - b);
      const m = s.length >> 1;
      return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
    });
    const u = new Float64Array(windows);
    for (let i = 0; i < windows; i++) u[i] = med[hours[i]];
    usual[id] = u;
  }
  const homePay = pay[home];
  return {
    home,
    windows,
    step: week.step,
    values,
    pay,
    cost: (model, p, i) =>
      cost(
        model,
        p,
        Number.isFinite(homePay[i]) ? homePay[i] : 0,
        homeValues[i] ?? null,
      ),
    confirmationMinutes: policy.confirmationMinutes,
    minRunMinutes: policy.minRunMinutes,
    tripsPerDay: Math.max(
      0,
      Math.min(
        budget.voluntaryPerDay,
        Math.floor(policy.maxSwitchesPerDay / 2),
      ),
    ),
    day,
    days: keys.size,
    usual,
    managerModels: managerModels.filter((m) => m !== home && pay[m]),
  };
}

/**
 * The last 7 days through a setup, in 10-minute windows (the engine's own rules where the data
 * allow): a rule arms when its model's demand is at or above its switch point in every window of
 * its hold (at least 10 min); the move lands one window later (the Manager's 5-minute final
 * check); it comes back when demand is below the back point, from 10 minutes after the move. A
 * new trip waits for the minimum run since the last switch, and a day allows `tripsPerDay` trips
 * (the restart budget). Several armed: the best-paying now. With `manager`, the spike lane's
 * approximation follows the rules in lane order (decision 3): pay at least 2x home's in the same
 * window and demand at least 2x its usual for two windows; home again after 30 minutes once
 * demand is under 0.4 or under 1.25x home's. Pay holds at a model's highest level with data;
 * each trip's round-trip cost is taken off when it starts.
 */
export function replay(
  ctx: ReplayContext,
  rules: ReplayRule[],
  manager = false,
): ReplayResult {
  const n = ctx.windows;
  const label: string[] = Array.from({ length: n }, () => ctx.home);
  const earned = new Float64Array(n);
  const switched = new Uint8Array(n);
  const zeros = () => Array.from({ length: ctx.days }, () => 0);
  const byDay = zeros();
  const tripsByDay = zeros();
  const refusedByDay = zeros();
  const stays: number[] = [];
  const usable = rules.filter((r) => ctx.pay[r.model] && r.model !== ctx.home);
  const need = usable.map((r) =>
    Math.max(1, Math.ceil(Math.max(10, r.holdMinutes) / (ctx.step / 60))),
  );
  const runs = new Int32Array(usable.length);
  const mModels = manager ? ctx.managerModels : [];
  const mRuns = new Int32Array(mModels.length);
  const minRun = Math.ceil((ctx.minRunMinutes * 60) / ctx.step);
  const ramp = Math.ceil((BACK_RAMP_MINUTES * 60) / ctx.step);
  const minStay = Math.ceil((MANAGER_APPROX.minStayMinutes * 60) / ctx.step);
  const confirm = Math.max(
    1,
    Math.ceil((ctx.confirmationMinutes * 60) / ctx.step),
  );
  const homeValues = ctx.values[ctx.home];
  const homePay = ctx.pay[ctx.home];
  let away: {
    model: string;
    rule: ReplayRule | null;
    from: number;
  } | null = null;
  let pending: { model: string; rule: ReplayRule | null; at: number } | null =
    null;
  let lastSwitch = -Infinity;
  let trips = 0,
    ruleTrips = 0,
    managerTrips = 0,
    awayWindows = 0,
    cost = 0;
  const value = (m: string, i: number) => ctx.values[m]?.[i] ?? null;
  const payOf = (m: string, i: number) => {
    const v = ctx.pay[m][i];
    return Number.isFinite(v) ? v : 0;
  };
  for (let i = 0; i < n; i++) {
    const d = ctx.day[i];
    if (pending && i >= pending.at) {
      away = { model: pending.model, rule: pending.rule, from: i };
      pending = null;
    }
    if (away) {
      const m = away.model;
      label[i] = m;
      earned[i] = payOf(m, i) / 6;
      awayWindows++;
      const p = value(m, i);
      const since = i - away.from;
      let end = false;
      if (away.rule) {
        end = since >= ramp && p != null && p < away.rule.backBelow;
      } else {
        const hp = homeValues[i] ?? null;
        end =
          since >= minStay &&
          p != null &&
          (p < MANAGER_APPROX.exitPressure ||
            (hp != null && p < MANAGER_APPROX.exitVsHome * hp));
      }
      if (end) {
        stays.push((since + 1) * (ctx.step / 60));
        away = null;
        lastSwitch = i;
      }
    } else {
      label[i] = ctx.home;
      earned[i] = payOf(ctx.home, i) / 6;
    }
    // Arming runs keep counting at home, even while a move waits.
    if (!away && !pending) {
      for (let k = 0; k < usable.length; k++) {
        const p = value(usable[k].model, i);
        runs[k] = p != null && p >= usable[k].switchAt ? runs[k] + 1 : 0;
      }
      for (let k = 0; k < mModels.length; k++) {
        const m = mModels[k];
        const p = value(m, i);
        const u = ctx.usual[m][i];
        const hp = homePay[i];
        const ok =
          p != null &&
          Number.isFinite(u) &&
          Number.isFinite(hp) &&
          hp > 0 &&
          ctx.pay[m][i] >= MANAGER_APPROX.payRatio * hp &&
          p >=
            MANAGER_APPROX.usualRatio * Math.max(u, MANAGER_APPROX.usualFloor);
        mRuns[k] = ok ? mRuns[k] + 1 : 0;
      }
      if (i - lastSwitch < minRun) continue;
      // Lane order: your rules first, then the Manager's spike lane.
      let best: { model: string; rule: ReplayRule | null; pay: number } | null =
        null;
      for (let k = 0; k < usable.length; k++)
        if (runs[k] >= need[k]) {
          const pay = payOf(usable[k].model, i);
          if (!best || pay > best.pay)
            best = { model: usable[k].model, rule: usable[k], pay };
        }
      if (!best)
        for (let k = 0; k < mModels.length; k++)
          if (mRuns[k] >= MANAGER_APPROX.windows) {
            const pay = payOf(mModels[k], i);
            if (!best || pay > best.pay)
              best = { model: mModels[k], rule: null, pay };
          }
      if (!best) continue;
      runs.fill(0);
      mRuns.fill(0);
      if (tripsByDay[d] >= ctx.tripsPerDay) {
        refusedByDay[d]++;
        continue;
      }
      const p = value(best.model, i) ?? 0;
      const c = ctx.cost(best.model, p, i);
      cost += c;
      byDay[d] -= c;
      trips++;
      if (best.rule) ruleTrips++;
      else managerTrips++;
      tripsByDay[d]++;
      switched[i] = 1;
      lastSwitch = i;
      pending = { model: best.model, rule: best.rule, at: i + confirm };
    }
  }
  if (away) stays.push((n - away.from) * (ctx.step / 60));
  let total = -cost;
  for (let i = 0; i < n; i++) {
    total += earned[i];
    byDay[ctx.day[i]] += earned[i];
  }
  return {
    label,
    earned,
    switched,
    trips,
    ruleTrips,
    managerTrips,
    awayWindows,
    cost,
    total,
    byDay,
    tripsByDay,
    refusedByDay,
    stays,
  };
}

export type RuleSim = {
  trips: number;
  awayHours: number;
  avgStayMinutes: number;
  /** vs staying home, switch costs taken off. */
  net: number;
  /** The most trips one day wanted (started + refused by the budget). */
  wantedMax: number;
};

/** One rule alone against staying home. */
export function simulateRule(
  ctx: ReplayContext,
  rule: ReplayRule,
  stay?: ReplayResult,
): RuleSim {
  const base = stay ?? replay(ctx, []);
  const r = replay(ctx, [rule]);
  const wanted = r.tripsByDay.map((t, d) => t + r.refusedByDay[d]);
  return {
    trips: r.trips,
    awayHours: (r.awayWindows * ctx.step) / 3600,
    avgStayMinutes: r.stays.length
      ? r.stays.reduce((a, b) => a + b, 0) / r.stays.length
      : 0,
    net: r.total - base.total,
    wantedMax: wanted.length ? Math.max(...wanted) : 0,
  };
}

export type Summary = {
  setup: ReplayResult;
  manager: ReplayResult;
  stay: ReplayResult;
  /** vs staying home. */
  setupNet: number;
  managerNet: number;
  warning: string | null;
};

/** The 7-day strip: this setup (in "Manager + my rules" with the Manager's approximation too),
 * the Manager alone and staying home. `spike` false (the demand-spike lane is off in this
 * build): the Manager makes no spike trips, alone or with your rules. */
export function summary(
  ctx: ReplayContext,
  rules: ReplayRule[],
  mode: Mode,
  homeName: string,
  spike = true,
): Summary {
  const stay = replay(ctx, []);
  const manager = spike ? replay(ctx, [], true) : stay;
  const setup = replay(ctx, rules, spike);
  const setupNet = setup.total - stay.total,
    managerNet = manager.total - stay.total;
  let warning: string | null = null;
  if (setupNet < -0.005)
    warning = `This setup would have earned ${usd(-setupNet)} less than staying on ${homeName} last week.`;
  else if (setupNet < managerNet - 0.005)
    warning = `This setup would have earned ${usd(managerNet - setupNet)} less than the Manager alone last week.`;
  return { setup, manager, stay, setupNet, managerNet, warning };
}

// -- Words ------------------------------------------------------------------------------------

/** '$0.13', '$0.085', '$0.0042'; '$0' at nothing. */
export function usd(x: number) {
  const a = Math.abs(x);
  if (a === 0) return '$0';
  const d = a >= 0.1 ? 2 : a >= 0.01 ? 3 : 4;
  return `$${a.toFixed(d)}`;
}
export const signed = (x: number) => `${x >= 0 ? '+' : '−'}${usd(x)}`;
/** A rate in cents per hour, as everywhere on Control (redesign spec §3, pass 2), in the app's
 * one cents rule (lib/model-pay.ts centsText): '14¢/h', '8.3¢/h', '<0.1¢/h', '0¢/h'. */
export function perHour(x: number) {
  const c = Math.abs(x) * 100;
  const cents =
    c >= 9.95
      ? `${Math.round(c)}`
      : c >= 0.05
        ? c.toFixed(1)
        : c > 0
          ? '<0.1'
          : '0';
  return `${cents}¢/h`;
}
/** A signed rate: '+2.1¢/h', '−0.6¢/h'. */
export const signedPerHour = (x: number) =>
  `${x >= 0 ? '+' : '−'}${perHour(x)}`;
/** '1.4', '0.25' (a step), '0.07' (a reading). */
export const level = (p: number) =>
  p >= 1 ? String(Number(p.toFixed(1))) : String(Number(p.toFixed(2)));
export const minutesText = (m: number) => durationText(m);

/** 'Qwen 3.8' from 'Qwen 3.8 27B', 'GPT-OSS' from 'GPT-OSS 20B': the name without its size. */
export function shortName(name: string) {
  const words = name.split(' ');
  const out: string[] = [];
  for (const w of words) {
    if (out.length && /^(\d+(\.\d+)?[BM]|A\d+B|E\d+B|MTP|QAT|VL)$/i.test(w))
      break;
    out.push(w);
    if (out.length >= 3) break;
  }
  return out.join(' ') || name;
}

/** Labels for the page: display names from the API, else the app's model label. One name per
 * model, the same as every other screen (glossary, Andrew Oct 6): the size stays, so Qwen 3.5 9B
 * and Qwen3.5 35B A3B never read as one model ("Qwen 3.5" / "Qwen3.5"). */
export function labels(models: { id: string; name: string | null }[]) {
  // The app's one label (lib/model-label.ts): these catalog names, else the name made from the
  // id ('EigenLabs/Qwen3.8-27B-4bit-mtp' → 'Qwen3.8 27B MTP', no org prefix).
  rememberModelNames(models);
  return { full: modelLabel, short: modelLabel };
}

/** A bar's marks as words, for screens without hover (phones): "Load 0.12 · 0.4× usual · switch
 * at 0.5 · back below 0.25". Andrew, Oct 4: the marks had no values to read; Oct 6 glossary: the
 * number is Load, and usual is always a ×usual number. (Moved from pay-zones.ts: Rules only.) */
export function markValues(
  pressure: number | null,
  usual: number | null,
  markers?: {
    switchAt?: number | null;
    backBelow?: number | null;
    manager?: number | null;
  },
) {
  const { switchAt, backBelow, manager } = markers ?? {};
  return [
    pressure != null ? `Load ${pressureText(pressure)}` : 'no reading now',
    pressure != null && usual != null && usual > 0
      ? timesUsual(pressure / usual)
      : null,
    switchAt != null ? `switch at ${pressureText(switchAt)}` : null,
    backBelow != null ? `back below ${pressureText(backBelow)}` : null,
    manager != null ? `Manager’s point ${pressureText(manager)}` : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** Where a curve's figures come from: 'Macs like yours', 'similar M4 Pro 48 GB Macs', … */
export function basisText(curve: PayCurve | null) {
  if (!curve) return 'no pay data yet';
  if (curve.who === 'like') return 'Macs like yours';
  if (curve.who === 'similar') return `similar ${classLabel(curve.cls)} Macs`;
  return 'all Macs on the network';
}

/** The Rules page's first line (1.62 redesign, DESIGN.md §4: the answer first): what the saved
 * rules do now, from this build's engine (native/switch_rules.py: a rule arms when a model's
 * Load stays at its switch point for the hold, and the trip ends when Load drops below the
 * point to come back). While rules wait (`reason`), the answer is why. */
export function rulesAnswer(
  view: Pick<SwitchRulesView, 'mode' | 'available' | 'reason' | 'rules'>,
  home: string | null,
  homeId: string | null = null,
  /** Known when the Manager is on (any value): with rules off, Recommended alone moves the Mac.
   * (It was the network-evidence switch, managerExcursions, until the home model went in 1.66.) */
  evidence: boolean | null = null,
): string {
  const name = home ?? 'the model it runs';
  if (view.mode === 'off' && view.available && evidence != null)
    return 'Rules are off. The Manager runs the recommended model, and moves only when another model clearly pays more here.';
  if (view.mode === 'off')
    return `Switching by rule is off: no rule moves this Mac off ${name}.`;
  const waiting = view.available ? '' : lockText(view.reason, name);
  if (waiting) return waiting;
  // The home model's own rule never runs (ruleBlocker), so it isn't counted.
  const allowed = Object.entries(view.rules).filter(
    ([id, r]) => r.allowed && id !== homeId,
  ).length;
  if (!allowed)
    return 'No model is set to Allowed yet, so nothing switches by rule.';
  return `Your rules are on for ${allowed} model${allowed === 1 ? '' : 's'}: the Manager leaves ${name} when a model’s Load stays at your switch point, and comes back when it drops.`;
}

/** The control status (GET /api/optimizer/control, native/optimizer_control.py), read for the
 * Manager's live mode: `actualMode` is the optimizer state's mode, the same one the engine's
 * pause_reason reads ('demand' = the Manager is on), and demandPolicy.managerExcursions is its
 * network-evidence switch. */
export const MANAGER_CONTROL_PATH = '/api/optimizer/control';
export function managerMode(
  value: unknown,
): { on: boolean; evidence: boolean | null } | null {
  if (!record(value) || typeof value.actualMode !== 'string') return null;
  const policy = record(value.demandPolicy) ? value.demandPolicy : {};
  const x = policy.managerExcursions;
  return {
    on: value.actualMode === 'demand',
    evidence: typeof x === 'number' && Number.isFinite(x) ? x === 1 : null,
  };
}

/** The rules' wait with the Manager's live mode (pass 3). The Rules page polls its view on its
 * own, so just after the Manager is turned on or off on Control › Now the view's 'off' can be
 * out of date: when the Manager's own mode is known (`managerOn`), it decides that one reason.
 * Every other reason stays the view's. */
export function liveRulesView<
  T extends Pick<SwitchRulesView, 'available' | 'reason'>,
>(view: T, managerOn: boolean | null): T {
  if (managerOn === true && view.reason === 'off')
    return { ...view, available: true, reason: null };
  if (managerOn === false && view.reason == null)
    return { ...view, available: false, reason: 'off' };
  return view;
}

/** Why rules wait, in plain words; '' when they run. */
export function lockText(reason: LockReason | null, home: string): string {
  switch (reason) {
    case 'off':
      return 'Rules run only while the Manager is on. Turn it on in Control › Now. Your rules are kept.';
    case 'autopilot':
      return 'Darkbloom Autopilot is on for this Mac, so your rules wait. They start again when Autopilot is off.';
    case 'many-models':
      return 'Darkbloom is offering three or more models, so BloomGauge doesn’t switch models and your rules wait. Pick one model, or a pair without Gemma, on Control › Now.';
    case 'legacy':
      return 'A scheduled test is still running. Your rules start when it ends.';
    case 'pinned':
      return `${home} is your pick, so your rules wait. On Now, choose Manager to let them run.`;
    case 'trial':
      return 'Your trial is running, so the Manager doesn’t run Recommended and your rules wait. End the trial to go back.';
    case 'setup-preview':
      return 'This is a preview. Rules can be saved once setup is finished.';
    case 'unavailable':
      return 'Manager Switching Rules couldn’t start in BloomGauge on this Mac. Restart BloomGauge to try again.';
    default:
      return '';
  }
}

// -- Warnings ---------------------------------------------------------------------------------

export type Warning = {
  code:
    | 'pays-less'
    | 'beyond-data'
    | 'slow-payback'
    | 'short-stays'
    | 'close-back'
    | 'replay-loses'
    | 'few-macs'
    | 'restart-limit'
    | 'below-manager'
    | 'large-first-load';
  text: string;
  /** The one-line text's explanation, behind ⓘ (TRIM rule 1). */
  info?: string;
  fix?: { label: string; patch: Partial<Rule> };
};

/** Plain warnings for one rule, real numbers and short names; at most one fix each; never a
 * reason not to save. */
export function warningsFor({
  rule,
  name,
  home,
  curve,
  homeUsd,
  cost,
  sim,
  managerPoint,
  failureChance,
  tripsPerDay,
  darkMinutes = DEFAULT_COST_INPUTS.darkMinutes,
}: {
  rule: Rule;
  name: string;
  home: string;
  curve: PayCurve | null;
  homeUsd: number | null;
  cost: number | null;
  sim: RuleSim | null;
  /** Unused since beta 58 (the Manager's lanes run in both modes). */
  mode?: Mode;
  /** The Manager's own point; none when its demand-spike lane is off in this build. */
  managerPoint:
    | (Pick<ManagerPoint, 'switchAt' | 'backBelow'> & {
        active?: boolean | null;
      })
    | null;
  failureChance: number;
  tripsPerDay: number;
  /** A failed load's minutes without work (costInputs.darkMinutes). */
  darkMinutes?: number;
}): Warning[] {
  const out: Warning[] = [];
  const thr = rule.switchAt,
    back = rule.backBelow;
  const est = payAt(curve, thr);
  const cross = crossing(curve, homeUsd);
  if (curve && thr > curve.top + 1e-9)
    out.push({
      code: 'beyond-data',
      text: `No pay data above ${level(curve.top)} yet`,
      info: `No pay data for ${name} above ${level(curve.top)} yet, so BloomGauge can’t say what it earns at Load ${level(thr)}, and Load may never get there.`,
    });
  if (est != null && homeUsd != null && est <= homeUsd) {
    const t = `At Load ${level(thr)} ${name} earns about ${perHour(est)}, less than ${home}’s usual ${perHour(homeUsd)}, so time on it likely loses money.`;
    if (cross != null) {
      const s = STEPS[stepAtLeast(cross)];
      out.push({
        code: 'pays-less',
        text: `${t} It starts beating ${home} near ${level(s)}.`,
        fix: {
          label: `Use ${level(s)}`,
          patch: { switchAt: s, backBelow: STEPS[stepAtLeast(cross * 0.7)] },
        },
      });
    } else
      out.push({
        code: 'pays-less',
        text: `${t} It hasn’t beaten ${home} at any Load seen so far.`,
        fix: { label: 'Turn off', patch: { allowed: false } },
      });
  }
  const gain = est != null && homeUsd != null ? est - homeUsd : null;
  const pb = gain != null && cost != null ? paybackMinutes(cost, gain) : null;
  if (
    gain != null &&
    gain > 0 &&
    cost != null &&
    pb != null &&
    pb > PAYBACK_WARN_MINUTES
  ) {
    const s = cross != null ? STEPS[stepAtLeast(cross * 1.3)] : null;
    out.push({
      code: 'slow-payback',
      text: `At Load ${level(thr)} ${name} earns only ${perHour(gain)} more than ${home}, so a switch needs about ${minutesText(pb)} at this level to earn back its ${usd(cost)} cost. Load rarely stays that high that long.`,
      ...(s != null && s > thr
        ? {
            fix: {
              label: `Use ${level(s)}`,
              patch: { switchAt: s, backBelow: STEPS[stepAtLeast(cross!)] },
            },
          }
        : {}),
    });
  }
  if (
    gain != null &&
    gain > 0 &&
    cost != null &&
    pb != null &&
    sim &&
    sim.trips > 0 &&
    sim.avgStayMinutes < pb
  )
    out.push({
      code: 'short-stays',
      text: `Stays at this level lasted about ${Math.round(sim.avgStayMinutes)} min last week, less than the ${pb} min it takes to earn back the ${usd(cost)} round trip. Hold longer or raise the point.`,
      ...(rule.holdMinutes < 20
        ? { fix: { label: 'Hold 20 min', patch: { holdMinutes: 20 } } }
        : {}),
    });
  const ti = stepIndex(thr),
    bi = stepIndex(back);
  if (ti - bi <= 1 && sim && sim.trips >= CLOSE_BACK_TRIPS) {
    const b = STEPS[Math.max(0, ti - 3)];
    out.push({
      code: 'close-back',
      text: `Coming back at ${level(back)}, this close to ${level(thr)}, made it switch ${sim.trips} times last week${cost != null ? `, at about ${usd(cost)} a round trip` : ''}.`,
      fix: { label: `Back below ${level(b)}`, patch: { backBelow: b } },
    });
  }
  if (
    sim &&
    sim.trips > 0 &&
    sim.net < -0.0005 &&
    (est == null || homeUsd == null || est > homeUsd)
  )
    out.push({
      code: 'replay-loses',
      text: `Replaying last week, this rule would have earned ${usd(-sim.net)} less than staying on ${home}.`,
    });
  if (sim && sim.wantedMax > tripsPerDay)
    out.push({
      code: 'restart-limit',
      text: `Last week this rule wanted ${sim.wantedMax} trips on its busiest day. BloomGauge allows about ${tripsPerDay} trips away a day so Darkbloom isn’t restarted too often, so some would have been skipped.`,
    });
  if (curve?.rough)
    out.push({
      code: 'few-macs',
      text:
        curve.who === 'all'
          ? `No Macs like yours report ${name} yet, so its pay comes from all Macs on the network and is rough.`
          : `Few Macs like yours run ${name}, so its pay comes from ${basisText(curve)} and is rough.`,
    });
  if (
    managerPoint &&
    managerPoint.active !== false &&
    thr < managerPoint.switchAt - 1e-9
  )
    out.push({
      code: 'below-manager',
      text: `The Manager only leaves ${home} for ${name} when it pays ${vsHome(2)}, from Load ${level(managerPoint.switchAt)} today. Your rule switches earlier.`,
    });
  if (failureChance >= LARGE_FAILURE)
    out.push({
      code: 'large-first-load',
      text: `${name} is large for this Mac’s memory: its first load here fails about ${Math.round(failureChance * 100)}% of the time, and a failed load leaves the Mac without work for about ${Math.round(darkMinutes)} minutes before ${home} is back.`,
    });
  return out;
}

