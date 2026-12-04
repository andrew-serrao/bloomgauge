// The optimizer's "manager" strategy as the UI reads it: GET /api/optimizer
// `demandAuto.manager` (native/manager.py view()). Every field is optional and
// read defensively: a malformed part is dropped, never the whole page, so a newer
// or older backend can add fields (evidence, arming, ledger) without breaking it.
import { approx } from './approx';
import { readAdvice, readCalls, type Advice, type Call } from './advisor';
import type { StepInput } from './estimate-source';
import { IDLE_WORD } from './glossary';
import { durationText } from './duration-text';
import type { StandIn } from './similar-class';

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown): v is string => typeof v === 'string' && !!v.trim();
const num = (v: unknown): number | null => (finite(v) ? v : null);
const str = (v: unknown): string | null => (text(v) ? v : null);
const bool = (v: unknown): boolean | null =>
  typeof v === 'boolean' ? v : null;

export type ManagerHome = {
  model: string;
  /**
   * manual | external (pins), history | network | current | fit (chosen by the manager).
   * network: the best model on Macs like this one while own history is too thin.
   * fit: a downloaded model that fits, after the home before it could never load here.
   */
  source: string | null;
  at: number | null;
  /** history: realized $ per ready hour; network: expected $/h on Macs like this one. */
  usdPerHour: number | null;
  hours: number | null;
  /** Days with ≥ 1 ready hour behind usdPerHour (history homes). */
  days: number | null;
  failures: number | null;
  failedAt: number | null;
  /** 'M5 Pro|48': the hardware class behind a network home. */
  cell?: string | null;
  /** Macs of that class serving the model alone (network homes). */
  providers?: number | null;
  /** A network home chosen on a stand-in class: this Mac's class had no public data yet
   * (native/similar_class.py; usdPerHour is then scaled to this Mac and shown as a range). */
  standIn?: StandIn | null;
  /** fit homes: 'network' | 'estimate' | 'size', why it was chosen (homeSource). */
  basis?: string | null;
  /** recommended homes (the Manager runs Recommended): the estimate's range and its basis,
   * "Your recent pay", "Your last hour", "Macs like yours" or "Rough estimate". */
  low?: number | null;
  high?: number | null;
  label?: string | null;
  /** The ladder step behind its estimate (lib/estimate-source.ts), while it follows Recommended. */
  step?: StepInput | null;
};
/**
 * A planned automatic home change away from the serving model (native/manager.py
 * network_home): it happens at `until` unless the user keeps `from` (a pin).
 */
export type HomeNotice = {
  model: string;
  from: string;
  at: number | null;
  until: number;
  /** Expected $/h on Macs like this one on `model`. */
  usdPerHour: number | null;
  /** This Mac's own $/ready-hour on `from` over the last day, when known. */
  ownUsdPerHour: number | null;
  /** Macs like this one on `from`, when enough of them serve it alone. */
  currentUsdPerHour: number | null;
  cell: string | null;
  /** Chosen on a stand-in class (ManagerHome.standIn). */
  standIn?: StandIn | null;
  /** How soon `model` usually gets its first paid request after the switch. */
  firstRequest?: FirstRequestLine | null;
  /**
   * 'fit': the last-resort home (native/manager.py last_resort, a 30-minute notice): `from` can
   * never load on this Mac (`tooBig`, model_fit's sentence) and `model` is a downloaded model that
   * fits, chosen by `basis` ('network' | 'estimate' | 'size'). No $ figures then.
   */
  kind?: string | null;
  basis?: string | null;
  tooBig?: string | null;
};
/**
 * The first paid request after a switch (native/first_request.py estimate): one plain line for
 * a switch confirmation or the Manager's planned change. 'queued': requests are waiting for the
 * model now; 'busy' / 'quiet': its network demand now (>= 0.5 requests per warm Mac is busy).
 * Source 'mac' once this Mac has 20+ switches in that band ("On this Mac, …").
 */
export type FirstRequestLine = {
  kind: 'queued' | 'busy' | 'quiet';
  source: 'network' | 'mac';
  text: string;
};
export function readFirstRequest(v: unknown): FirstRequestLine | null {
  if (
    !record(v) ||
    !text(v.text) ||
    !(v.kind === 'queued' || v.kind === 'busy' || v.kind === 'quiet') ||
    !(v.source === 'network' || v.source === 'mac')
  )
    return null;
  return { kind: v.kind, source: v.source, text: v.text };
}
export type ManagerExcursion = {
  target: string;
  from: string | null;
  startedAt: number | null;
  predictedUsdPerHour: number | null;
  /** Realized $/h while away, when the backend reports it. */
  realizedUsdPerHour: number | null;
  reason: string | null;
  maxMinutes: number | null;
  endReason: string | null;
  endedAt: number | null;
  /**
   * 'spike': started by the demand-spike lane (deleted in 58; old rows); 'manual-trial':
   * your trial from the model picker (native/manager.py TRIAL_KIND).
   */
  kind?: string | null;
  /** A trial: when it goes back home (null: until you end it). */
  until?: number | null;
  /** A trial or a booked excursion: what home would likely have paid per hour meanwhile. */
  homeUsdPerHour?: number | null;
  /** A finished excursion's result was booked (realized and home pay are final). */
  booked?: boolean;
  /** Why it ended, as a code ('time-up', 'ended', 'load-failed', 'early-exit', …). */
  endCode?: string | null;
  /** A trip your switch rule started (kind 'rule'): the rule as it was when it switched. */
  rule?: RuleSnapshot | null;
};
/** A switch rule as the engine booked it on its trip (native/switch_rules.py propose). */
export type RuleSnapshot = {
  switchAt: number | null;
  backBelow: number | null;
  holdMinutes: number | null;
};
/** Who decides with the Manager on (Switch rules, beta 52): the Manager with your rules, or
 * only your rules; and how many rules are allowed. Absent from older backends. */
/** Beta 58: 'off' | 'manager' | 'custom'; an older Mac sends 'both' | 'mine'. */
export type ManagerRules = {
  mode: 'off' | 'manager' | 'custom' | 'both' | 'mine';
  allowed: number | null;
  /** Standard: the model it is weighing a switch to, with its clock; absent from older backends. */
  watch?: ManagerWatch | null;
};
/** The Manager weighing a switch (native/switch_rules.py watch_view), Standard only.
 * 'watching': ahead of the bar for part of the hold; 'final': the hold is met, the final check is
 * next; 'held': a gate (minimum run, daily cap, restart budget, memory) is in the way; 'under':
 * ahead of home but under the bar, nothing counts yet; 'reset': it fell back under the bar;
 * 'idle': no model is ahead of home; 'away': another model than home is serving (`model` is
 * null for both). */
export type WatchState =
  | 'watching'
  | 'final'
  | 'held'
  | 'under'
  | 'reset'
  | 'idle'
  | 'away';
export type ManagerWatch = {
  model: string | null;
  state: WatchState;
  /** When the first counted window began, and when the hold is met (epoch seconds). */
  since: number | null;
  armsAt: number | null;
  /** The whole hold, before the final check. */
  holdMinutes: number | null;
  /** The lead is at least twice the bar, so the short hold applies (switch_rules.py FAST_SHARE). */
  fast: boolean;
  passing: number;
  needed: number | null;
  /** The model's pay now minus home's, and what it must beat (dollars an hour). */
  gain: number | null;
  need: number | null;
  /** The bar's three parts (dollars an hour, adding up to `need`): the switch's cost over 2 hours,
   * the small fixed floor, and the margin for how far the estimate may be off. */
  needParts: { cost: number; floor: number; margin: number } | null;
  /** The margin as a share of home's pay, and where it came from: 'measured' on this Mac's own
   * predicted-versus-earned history, or the 'default' 40% (before it has any, or for a pair priced
   * from Macs like yours). */
  marginShare: number | null;
  marginBasis: 'measured' | 'default' | null;
  /** 'held': the gate in words, and when it lets go. */
  whyText: string | null;
  until: number | null;
  /** It fell back under the bar: when, and how long it had held. */
  reset: { at: number; heldMinutes: number } | null;
  /** Every model priced against home, the furthest ahead first (native/switch_rules.py
   * candidate_rows): the Manager weighs them all at once, and the card lists them. */
  candidates: ManagerCandidate[];
};
/** One model's standing against home in the Manager's Standard test (dollars an hour). 'final':
 * the hold is met; 'watching': ahead of the bar for part of the hold; 'held': a gate is in the
 * way; 'under': ahead of home but under the bar; 'behind': not ahead of home. */
export type CandidateState = 'final' | 'watching' | 'held' | 'under' | 'behind';
export type ManagerCandidate = {
  model: string;
  state: CandidateState;
  usdPerHour: number;
  homeUsdPerHour: number;
  gain: number;
  need: number;
  passing: number;
  needed: number | null;
  /** 'own' (this Mac's curves) or 'class' (Macs like yours). */
  basis: string | null;
  whyText: string | null;
};
export type ManagerRecovery = {
  failedTarget: string | null;
  previous: string | null;
  at: number | null;
  attempts: number | null;
  interrupted: boolean;
};
export type ManagerWatchdog = {
  darkSince: number | null;
  windowSeconds: number | null;
  attempts: number | null;
  nextAt: number | null;
  reason: string | null;
};
export type EvidenceRow = {
  model: string;
  usdPerHour: number | null;
  low: number | null;
  high: number | null;
  ratio: number | null;
  ratioLow: number | null;
  providers: number | null;
  source: string | null;
  eligible: boolean | null;
  why: string | null;
  /** The Manager's one rule (Oct 6): ten-minute checks recorded in the window, how many it
   * needs, and at how many the model paid more than home. Absent from an older backend. */
  checks?: number | null;
  needed?: number | null;
  ahead?: number | null;
  /** An older backend's trials (none since Oct 6). */
  trial?: boolean | null;
  /** Its lowest hourly demand over its usual level, the last two hours (older backends). */
  demandRatio?: number | null;
};
/** A model that paid less than home on an excursion needs stronger evidence for a while. */
export type EvidenceLesson = {
  model: string;
  triedAt: number | null;
  until: number;
  home: string | null;
  code: string | null;
  factor: number | null;
};
export type ManagerEvidence = {
  cell: string | null;
  updatedAt: number | null;
  home: string | null;
  homeUsdPerHour: number | null;
  rows: EvidenceRow[];
  /** Absent before this backend learned per model. */
  lessons?: EvidenceLesson[];
  /** Demand over usual a trial needed (1.5; older backends, no trials since Oct 6). */
  trialDemandRatio?: number | null;
  /** The one rule's numbers (Oct 6): the window in minutes, the bar over home's average and the
   * fewest Macs like this one on each model. Absent from an older backend. */
  windowMinutes?: number | null;
  bar?: number | null;
  minPeers?: number | null;
};
export type ManagerArming = {
  model: string;
  since: number | null;
  checks: number | null;
  needed: number | null;
  ratio: number | null;
  /** Seconds between checks (600: the one rule's ten-minute checks; 3600: hourly, before Oct 6). */
  checkSeconds?: number | null;
  /** Seconds of checks ahead of home before a move (the window; before Oct 6, first check to the
   * earliest move). */
  neededSeconds?: number | null;
};
export type ManagerLedger = {
  days: number | null;
  count: number | null;
  gainUsd: number | null;
  predictedUsd: number | null;
  enabled: boolean | null;
  disabledReason: string | null;
};
/** One model's standing (model_standing.py): both lanes' verdicts and this Mac's own pay. */
export type StandingState =
  | 'home'
  | 'serving'
  | 'switching'
  | 'building'
  | 'waiting'
  | 'blocked';
export type StandingRow = {
  model: string;
  state: StandingState;
  /** The one line the page shows under the model. */
  text: string;
  /** Who moved it while it is serving: a rule, pay, a trial, the starved lane. */
  by: 'rule' | 'pay' | 'trial' | 'starved' | null;
  /** This Mac's own paid $/ready hour on it, last 7 days, and the hours behind it. */
  ownUsdPerHour: number | null;
  ownHours: number | null;
  /** Others like this Mac: $/Mac-hour at list price, newest window, and how many Macs. */
  peerUsdPerHour: number | null;
  peerMacs: number | null;
  /** Load per warm Mac now and its rule's point; null without an allowed rule. */
  load: number | null;
  switchAt: number | null;
  /** Seconds from a switch to this model's first paid job: this Mac's median once it has 3 or more
   * switches to it (`firstJobOwn`), else the 5-minute default. */
  firstJobSeconds: number | null;
  firstJobOwn: boolean;
};
export type ModelStanding = { rows: StandingRow[]; note: string | null };

export type ManagerView = {
  strategy: 'manager';
  active: boolean;
  action: string | null;
  reason: string | null;
  home: ManagerHome | null;
  pinned: boolean;
  proposal: {
    target: string;
    reason: string | null;
    predictedUsdPerHour: number | null;
    /** 'explore': the Manager's one-hour trial of a model with no real pay yet (native/explore.py). */
    kind?: string | null;
  } | null;
  excursion: ManagerExcursion | null;
  lastExcursion: ManagerExcursion | null;
  recovery: ManagerRecovery | null;
  watchdog: ManagerWatchdog | null;
  retryAt: number | null;
  blocked: { model: string; until: number }[];
  lastGood: { model: string; at: number | null } | null;
  lastAction: {
    action: string | null;
    model: string | null;
    at: number | null;
    success: boolean | null;
  } | null;
  evidence: ManagerEvidence | null;
  arming: ManagerArming | null;
  ledger: ManagerLedger | null;
  /** Absent before this backend could plan home changes. */
  homeNotice?: HomeNotice | null;
  /** Switch rules (beta 52); absent from older backends. */
  rules?: ManagerRules | null;
  /** Every model in a few words (1.63); absent from older backends. */
  standing?: ModelStanding | null;
  /** The model expected pay names for this Mac now (native/recommend.py); absent from older
   * backends. */
  recommended?: ManagerRecommended | null;
  /** Whether the Manager runs Recommended (recommend.follow_view); absent from older backends.
   * While on, `home` is its target (source 'recommended') unless your pick holds. */
  following?: ManagerFollowing | null;
  /** Who holds the Mac while it runs Recommended (3-second summary): nothing moves. */
  followPaused?: FollowPause | null;
};

/** Who holds the Mac (#136): Pause on battery, Pause now, a Darkbloom add-on, or serving again
 * in a moment; 'paused' when the backend can't tell. A boolean `true` (older backend) is 'battery'. */
export type FollowPause = 'battery' | 'user' | 'addon' | 'resuming' | 'paused';

const FOLLOW_PAUSED: Record<FollowPause, string> = {
  battery: 'Paused on battery. Nothing moves until the pause ends.',
  user: 'Paused by you. Nothing moves until you tap Resume now.',
  addon: 'A Darkbloom add-on holds this Mac. Nothing moves until it lets go.',
  resuming: 'Darkbloom is serving again in a moment. Nothing moves until then.',
  paused: 'Paused. Nothing moves until the pause ends.',
};

function followPause(value: unknown): FollowPause | null {
  if (value === true) return 'battery';
  return typeof value === 'string' && value in FOLLOW_PAUSED ? (value as FollowPause) : null;
}

/** The Manager runs Recommended: its target and the model leading to replace it. */
export type ManagerFollowing = {
  on: boolean;
  target: string | null;
  since: number | null;
  /** Another model recommended now: the Manager moves to it at `until` if it stays ahead,
   * unless it waits ('limit': moved twice this hour; 'back': left it under 30 min ago). */
  lead: {
    model: string;
    since: number | null;
    until: number;
    waiting: 'limit' | 'back' | null;
  } | null;
  /** Moves this hour. */
  moves: number;
};
export const RECOMMENDED_SOURCE = 'recommended';

/** One model's expected pay per hour as native/recommend.py lists it (USD per hour). */
export type RecommendedModel = {
  model: string;
  usdPerHour: number | null;
  low: number | null;
  high: number | null;
  /** "Your recent pay", "Your last hour", "Macs like yours" or "Rough estimate"
   * (native/expected_pay.py). */
  label: string | null;
  /** The ladder step behind it (lib/estimate-source.ts); null from an older backend. */
  step: StepInput | null;
};
/** One of the models Recommended weighs (recommend.py `ranked`, best first after switch cost). */
export type RankedModel = RecommendedModel & {
  /** The model on the Mac now. */
  serving: boolean;
};
/** Why a model is not weighed: a network ("Rough") estimate, a pay wave, held back after a
 * failed load, or not downloaded. */
export type SkipReason = 'rough' | 'wave' | 'held' | 'download';
export type SkippedModel = RecommendedModel & { why: SkipReason };
const SKIP_REASONS: readonly string[] = ['rough', 'wave', 'held', 'download'];
export type ManagerRecommended = RecommendedModel & {
  /** The same model as home (or your pick). */
  agrees: boolean;
  /** Home beside it: its estimate when it has one, else its name only. */
  home: RecommendedModel | null;
  /** Every model it weighs, best first (up to 5); empty from older backends. */
  ranked: RankedModel[];
  /** Models it does not weigh that pay more than the serving one, with why (recommend.py
   * `skipped`, up to 3); empty from older backends. */
  skipped: SkippedModel[];
  /** The advisor's call (native/advice.py); null from older backends. */
  advice: Advice | null;
  /** The last two days' calls, newest first, with their grades. */
  calls: Call[];
};

const CLASS = /^M\d{1,2}( (Pro|Max|Ultra))?\|\d+$/;
/** A stand-in class as the backend sends it (similar_class.choose), or null. */
export function readStandInHome(v: unknown): StandIn | null {
  if (!record(v) || !text(v.cell) || !text(v.for)) return null;
  if (!CLASS.test(v.cell) || !CLASS.test(v.for)) return null;
  const positive = (x: unknown, d: number) => (finite(x) && x > 0 ? x : d);
  return {
    cell: v.cell,
    for: v.for,
    step: finite(v.step) ? v.step : 0,
    ratio: positive(v.ratio, 1),
    low: positive(v.low, 0.6),
    high: positive(v.high, 1.7),
  };
}

function home(v: unknown): ManagerHome | null {
  if (!record(v) || !text(v.model)) return null;
  return {
    model: v.model,
    source: str(v.source),
    at: num(v.at),
    usdPerHour: num(v.usdPerHour),
    hours: num(v.hours),
    days: num(v.days),
    failures: num(v.failures),
    failedAt: num(v.failedAt),
    cell: str(v.cell),
    providers: num(v.providers),
    standIn: readStandInHome(v.standIn),
    basis: str(v.basis),
    low: num(v.low),
    high: num(v.high),
    label: str(v.label),
    step: stepSource(v),
  };
}
function recommendedModel(v: unknown): RecommendedModel | null {
  if (!record(v) || !text(v.model)) return null;
  return {
    model: v.model,
    usdPerHour: num(v.usdPerHour),
    low: num(v.low),
    high: num(v.high),
    label: str(v.label),
    step: stepSource(v),
  };
}

/** The ladder step an estimate as recommend.py lists it stands on (`tier`, `paid`, `ownWeight`),
 * or null without a tier. */
export function stepSource(v: Record<string, unknown>): StepInput | null {
  const tier = v.tier;
  if (tier !== 'own' && tier !== 'class' && tier !== 'network') return null;
  return {
    tier,
    paid: tier === 'class' && v.paid === true,
    ownWeight: tier === 'own' ? num(v.ownWeight) : null,
    ...(tier === 'class' && v.paid === true && num(v.macs) != null ? { macs: num(v.macs) } : {}),
  };
}
export function readRecommended(v: unknown): ManagerRecommended | null {
  const best = recommendedModel(v);
  if (!record(v) || !best || best.usdPerHour == null) return null;
  const ranked: RankedModel[] = [];
  for (const r of Array.isArray(v.ranked) ? v.ranked : []) {
    const m = recommendedModel(r);
    if (m && m.usdPerHour != null && record(r))
      ranked.push({ ...m, serving: r.serving === true });
  }
  const skipped: SkippedModel[] = [];
  for (const r of Array.isArray(v.skipped) ? v.skipped : []) {
    const m = recommendedModel(r);
    if (m && m.usdPerHour != null && record(r) && SKIP_REASONS.includes(r.why as string))
      skipped.push({ ...m, why: r.why as SkipReason });
  }
  return {
    ...best,
    agrees: v.agrees === true,
    home: recommendedModel(v.home),
    ranked,
    skipped,
    advice: readAdvice(v.advice),
    calls: readCalls(v.calls),
  };
}
export function readFollowing(v: unknown): ManagerFollowing | null {
  if (!record(v)) return null;
  const lead = v.lead;
  return {
    on: v.on === true,
    target: str(v.target),
    since: num(v.since),
    lead:
      record(lead) && text(lead.model) && finite(lead.until)
        ? {
            model: lead.model,
            since: num(lead.since),
            until: lead.until,
            waiting:
              lead.waiting === 'limit' || lead.waiting === 'back'
                ? lead.waiting
                : null,
          }
        : null,
    moves: finite(v.moves) ? v.moves : 0,
  };
}
/** The Manager runs Recommended now: following is on and its target is the home (not your
 * pick, and not before the target is set). */
export function followsRecommended(view: ManagerView): boolean {
  return (
    !!view.following?.on &&
    !view.pinned &&
    view.home?.source === RECOMMENDED_SOURCE
  );
}
export function readHomeNotice(v: unknown): HomeNotice | null {
  if (!record(v) || !text(v.model) || !text(v.from) || !finite(v.until))
    return null;
  return {
    model: v.model,
    from: v.from,
    at: num(v.at),
    until: v.until,
    usdPerHour: num(v.usdPerHour),
    ownUsdPerHour: num(v.ownUsdPerHour),
    currentUsdPerHour: num(v.currentUsdPerHour),
    cell: str(v.cell),
    standIn: readStandInHome(v.standIn),
    firstRequest: readFirstRequest(v.firstRequest),
    kind: str(v.kind),
    basis: str(v.basis),
    tooBig: str(v.tooBig),
  };
}
/** The rule on a rule trip: `rule`, else the evidence the engine booked (its rule snapshot). */
export function readRuleSnapshot(v: unknown): RuleSnapshot | null {
  const r = record(v) ? (record(v.rule) ? v.rule : v.evidence) : null;
  if (!record(r)) return null;
  const switchAt = num(r.switchAt),
    backBelow = num(r.backBelow);
  if (switchAt == null && backBelow == null) return null;
  return { switchAt, backBelow, holdMinutes: num(r.holdMinutes) };
}
/** Who decides, from the Manager's view or summary (`rules`), read defensively. */
export function readManagerRules(v: unknown): ManagerRules | null {
  if (!record(v)) return null;
  const rules = v.rules;
  const allowed = finite(v.allowed)
    ? v.allowed
    : record(rules)
      ? Object.values(rules).filter((r) => record(r) && r.allowed === true)
          .length
      : Array.isArray(rules)
        ? rules.filter((r) => record(r) && r.allowed === true).length
        : null;
  const mode = ['off', 'manager', 'custom', 'mine'].includes(v.mode as string)
    ? (v.mode as ManagerRules['mode'])
    : 'both';
  return {
    mode,
    allowed,
    ...(record(v.watch) ? { watch: readWatch(v.watch) } : {}),
  };
}
const WATCH_STATES: readonly string[] = [
  'watching',
  'final',
  'held',
  'under',
  'reset',
  'idle',
  'away',
];
function readWatch(v: unknown): ManagerWatch | null {
  if (!record(v)) return null;
  if (!WATCH_STATES.includes(v.state as string)) return null;
  if (v.state !== 'idle' && v.state !== 'away' && !text(v.model)) return null;
  const r = record(v.reset) ? v.reset : null;
  return {
    model: str(v.model),
    state: v.state as WatchState,
    since: num(v.since),
    armsAt: num(v.armsAt),
    holdMinutes: num(v.holdMinutes),
    fast: v.fast === true,
    passing: finite(v.passing) ? v.passing : 0,
    needed: num(v.needed),
    gain: num(v.gain),
    need: num(v.need),
    needParts:
      record(v.needParts) &&
      finite(v.needParts.cost) &&
      finite(v.needParts.floor) &&
      finite(v.needParts.margin)
        ? {
            cost: v.needParts.cost,
            floor: v.needParts.floor,
            margin: v.needParts.margin,
          }
        : null,
    marginShare: num(v.marginShare),
    marginBasis:
      v.marginBasis === 'measured' || v.marginBasis === 'default'
        ? v.marginBasis
        : null,
    whyText: str(v.whyText),
    until: num(v.until),
    reset:
      r && finite(r.at) && finite(r.heldMinutes)
        ? { at: r.at, heldMinutes: r.heldMinutes }
        : null,
    candidates: Array.isArray(v.candidates)
      ? v.candidates.flatMap(readCandidate)
      : [],
  };
}
const CANDIDATE_STATES: readonly string[] = [
  'final',
  'watching',
  'held',
  'under',
  'behind',
];
function readCandidate(v: unknown): ManagerCandidate[] {
  if (
    !record(v) ||
    !text(v.model) ||
    !CANDIDATE_STATES.includes(v.state as string) ||
    !finite(v.usdPerHour) ||
    !finite(v.homeUsdPerHour) ||
    !finite(v.gain) ||
    !finite(v.need)
  )
    return [];
  return [
    {
      model: v.model,
      state: v.state as CandidateState,
      usdPerHour: v.usdPerHour,
      homeUsdPerHour: v.homeUsdPerHour,
      gain: v.gain,
      need: v.need,
      passing: finite(v.passing) ? v.passing : 0,
      needed: num(v.needed),
      basis: str(v.basis),
      whyText: str(v.whyText),
    },
  ];
}
function excursion(v: unknown): ManagerExcursion | null {
  if (!record(v) || !text(v.target)) return null;
  return {
    target: v.target,
    from: str(v.from),
    startedAt: num(v.startedAt),
    predictedUsdPerHour: num(v.predictedUsdPerHour),
    realizedUsdPerHour: num(v.realizedUsdPerHour),
    reason: str(v.reason),
    maxMinutes: num(v.maxMinutes),
    endReason: str(v.endReason),
    endedAt: num(v.endedAt),
    kind: str(v.kind),
    until: num(v.until),
    homeUsdPerHour: num(v.homeUsdPerHour),
    booked: v.booked === true,
    endCode: str(v.endCode),
    rule: v.kind === RULE_KIND ? readRuleSnapshot(v) : null,
  };
}
function evidenceRow(v: unknown): EvidenceRow | null {
  if (!record(v) || !text(v.model)) return null;
  return {
    model: v.model,
    usdPerHour: num(v.usdPerHour),
    low: num(v.low),
    high: num(v.high),
    ratio: num(v.ratio),
    ratioLow: num(v.ratioLow),
    providers: num(v.providers),
    source: str(v.source),
    eligible: bool(v.eligible),
    why: str(v.why),
    checks: num(v.checks),
    needed: num(v.needed),
    ahead: num(v.ahead),
    trial: bool(v.trial),
    demandRatio: num(v.demandRatio),
  };
}
const STANDING_STATES: readonly string[] = [
  'home',
  'serving',
  'switching',
  'building',
  'waiting',
  'blocked',
];
const STANDING_BY: readonly string[] = ['rule', 'pay', 'trial', 'starved'];
function standingRow(v: unknown): StandingRow | null {
  if (!record(v) || !text(v.model) || !text(v.text)) return null;
  if (!STANDING_STATES.includes(v.state as string)) return null;
  return {
    model: v.model,
    state: v.state as StandingState,
    text: v.text,
    by: STANDING_BY.includes(v.by as string)
      ? (v.by as StandingRow['by'])
      : null,
    ownUsdPerHour: num(v.ownUsdPerHour),
    ownHours: num(v.ownHours),
    peerUsdPerHour: num(v.peerUsdPerHour),
    peerMacs: num(v.peerMacs),
    load: num(v.load),
    switchAt: num(v.switchAt),
    firstJobSeconds: num(v.firstJobSeconds),
    firstJobOwn: v.firstJobOwn === true,
  };
}
/** The model-by-model standing, or null when absent or unreadable (an older backend). */
export function readStanding(v: unknown): ModelStanding | null {
  if (!record(v) || !Array.isArray(v.rows)) return null;
  const rows = v.rows
    .slice(0, 32)
    .map(standingRow)
    .filter((r): r is StandingRow => !!r);
  return rows.length ? { rows, note: str(v.note) } : null;
}
function lesson(v: unknown): EvidenceLesson | null {
  if (!record(v) || !text(v.model) || !finite(v.until)) return null;
  return {
    model: v.model,
    triedAt: num(v.triedAt),
    until: v.until,
    home: str(v.home),
    code: str(v.code),
    factor: num(v.factor),
  };
}
function evidence(v: unknown): ManagerEvidence | null {
  if (!record(v) || !Array.isArray(v.rows)) return null;
  const rows = v.rows
    .slice(0, 64)
    .map(evidenceRow)
    .filter((r): r is EvidenceRow => !!r);
  return {
    cell: str(v.cell),
    updatedAt: num(v.updatedAt),
    home: str(v.home),
    homeUsdPerHour: num(v.homeUsdPerHour),
    rows,
    lessons: (Array.isArray(v.lessons) ? v.lessons : [])
      .slice(0, 32)
      .map(lesson)
      .filter((l): l is EvidenceLesson => !!l),
    trialDemandRatio: num(v.trialDemandRatio),
    windowMinutes: num(v.windowMinutes),
    bar: num(v.bar),
    minPeers: num(v.minPeers),
  };
}

/** The manager view, or null when absent (an older backend, or an unreadable view). */
export function readManager(value: unknown): ManagerView | null {
  if (!record(value) || value.strategy !== 'manager') return null;
  const recovery = value.recovery;
  const watchdog = value.watchdog;
  const proposal = value.proposal;
  const good = value.lastGood;
  const last = value.lastAction;
  const arming = value.arming;
  const ledger = value.ledger;
  return {
    strategy: 'manager',
    active: value.active === true,
    action: str(value.action),
    reason: str(value.reason),
    home: home(value.home),
    pinned: value.pinned === true,
    proposal:
      record(proposal) && text(proposal.target)
        ? {
            target: proposal.target,
            reason: str(proposal.reason),
            predictedUsdPerHour: num(proposal.predictedUsdPerHour),
            kind: str(proposal.kind),
          }
        : null,
    excursion: excursion(value.excursion),
    lastExcursion: excursion(value.lastExcursion),
    recovery: record(recovery)
      ? {
          failedTarget: str(recovery.failedTarget),
          previous: str(recovery.previous),
          at: num(recovery.at),
          attempts: num(recovery.attempts),
          interrupted: recovery.interrupted === true,
        }
      : null,
    watchdog: record(watchdog)
      ? {
          darkSince: num(watchdog.darkSince),
          windowSeconds: num(watchdog.windowSeconds),
          attempts: num(watchdog.attempts),
          nextAt: num(watchdog.nextAt),
          reason: str(watchdog.reason),
        }
      : null,
    retryAt: num(value.retryAt),
    blocked: (Array.isArray(value.blocked) ? value.blocked : [])
      .filter(
        (b): b is { model: string; until: number } =>
          record(b) && text(b.model) && finite(b.until),
      )
      .map((b) => ({ model: b.model, until: b.until })),
    lastGood:
      record(good) && text(good.model)
        ? { model: good.model, at: num(good.at) }
        : null,
    lastAction: record(last)
      ? {
          action: str(last.action),
          model: str(last.model),
          at: num(last.at),
          success: bool(last.success),
        }
      : null,
    evidence: evidence(value.evidence),
    homeNotice: readHomeNotice(value.homeNotice),
    rules: readManagerRules(value.rules),
    standing: readStanding(value.standing),
    recommended: readRecommended(value.recommended),
    following: readFollowing(value.following),
    arming:
      record(arming) && text(arming.model)
        ? {
            model: arming.model,
            since: num(arming.since),
            checks: num(arming.checks),
            needed: num(arming.needed),
            ratio: num(arming.ratio),
            checkSeconds: num(arming.checkSeconds),
            neededSeconds: num(arming.neededSeconds),
          }
        : null,
    ledger: record(ledger)
      ? {
          days: num(ledger.days),
          count: num(ledger.count),
          gainUsd: num(ledger.gainUsd),
          predictedUsd: num(ledger.predictedUsd),
          enabled: bool(ledger.enabled),
          disabledReason: str(ledger.disabledReason),
        }
      : null,
  };
}

/**
 * The compact manager status on GET /api/optimizer/control (polled every 3 s;
 * native/manager.py control_summary).
 */
export type ManagerSummary = {
  at: number | null;
  active: boolean;
  home: string | null;
  /** 'recommended' while the Manager runs Recommended; absent from older backends. */
  homeSource?: string | null;
  /** Who holds the Mac while the Manager runs Recommended (#136's pause). */
  followPaused?: FollowPause | null;
  pinned: boolean;
  /**
   * A pick made under the manager that is switching now: it becomes the pin and the manager
   * resumes when the switch ends. Meanwhile the backend's mode reads Off. Absent from older
   * backends.
   */
  pick?: string | null;
  /** The pick is a trial: its hours (0: until you end it). */
  pickTrialHours?: number | null;
  action: string | null;
  reason: string | null;
  watchdog: { darkSince: number | null; reason: string | null } | null;
  recovery: {
    failedTarget: string | null;
    previous: string | null;
    at: number | null;
    attempts: number | null;
  } | null;
  excursion: {
    target: string;
    startedAt: number | null;
    predictedUsdPerHour: number | null;
    realizedUsdPerHour: number | null;
    endReason: string | null;
    kind?: string | null;
    /** A trial: where it began (home), its length and when it goes back. */
    from?: string | null;
    maxMinutes?: number | null;
    until?: number | null;
    /** A rule trip: the rule. */
    rule?: RuleSnapshot | null;
  } | null;
  arming: {
    model: string;
    since: number | null;
    checks: number | null;
    needed: number | null;
    checkSeconds: number | null;
    neededSeconds: number | null;
  } | null;
  /** Undefined from a backend that predates planned home changes. */
  homeNotice?: HomeNotice | null;
  /** Switch rules: who decides (absent from older backends). */
  rules?: ManagerRules | null;
};

export function readManagerSummary(value: unknown): ManagerSummary | null {
  if (!record(value)) return null;
  const { watchdog, recovery, excursion: ex, arming } = value;
  return {
    at: num(value.at),
    active: value.active === true,
    home: str(value.home),
    homeSource: str(value.homeSource),
    followPaused: followPause(value.followPaused),
    pinned: value.pinned === true,
    pick: str(value.pick),
    pickTrialHours: num(value.pickTrialHours),
    ...('homeNotice' in value
      ? { homeNotice: readHomeNotice(value.homeNotice) }
      : {}),
    ...('rules' in value ? { rules: readManagerRules(value.rules) } : {}),
    action: str(value.action),
    reason: str(value.reason),
    watchdog: record(watchdog)
      ? { darkSince: num(watchdog.darkSince), reason: str(watchdog.reason) }
      : null,
    recovery: record(recovery)
      ? {
          failedTarget: str(recovery.failedTarget),
          previous: str(recovery.previous),
          at: num(recovery.at),
          attempts: num(recovery.attempts),
        }
      : null,
    excursion:
      record(ex) && text(ex.target)
        ? {
            target: ex.target,
            startedAt: num(ex.startedAt),
            predictedUsdPerHour: num(ex.predictedUsdPerHour),
            realizedUsdPerHour: num(ex.realizedUsdPerHour),
            endReason: str(ex.endReason),
            kind: str(ex.kind),
            from: str(ex.from),
            maxMinutes: num(ex.maxMinutes),
            until: num(ex.until),
            rule: ex.kind === RULE_KIND ? readRuleSnapshot(ex) : null,
          }
        : null,
    arming:
      record(arming) && text(arming.model)
        ? {
            model: arming.model,
            since: num(arming.since),
            checks: num(arming.checks),
            needed: num(arming.needed),
            checkSeconds: num(arming.checkSeconds),
            neededSeconds: num(arming.neededSeconds),
          }
        : null,
  };
}

/**
 * The 30-second manager view with the 3-second summary's fresher facts laid over it:
 * on/off, pin, home model, what it is doing and why, watchdog, recovery, excursion
 * and arming. Evidence, ledger and the rest stay from the full view.
 */
export function withSummary(
  view: ManagerView | null,
  summary: ManagerSummary | null,
): ManagerView | null {
  if (!view || !summary) return view;
  const homeChanged = summary.home !== (view.home?.model ?? null);
  const home = !summary.home
    ? null
    : homeChanged
      ? {
          model: summary.home,
          // The status's own source: a pick you chose ('chosen') stays your pick here too.
          source: summary.pinned ? 'manual' : (summary.homeSource ?? null),
          at: null,
          usdPerHour: null,
          hours: null,
          days: null,
          failures: null,
          failedAt: null,
        }
      : view.home;
  const ex = summary.excursion;
  const armed = summary.arming;
  return {
    ...view,
    followPaused: summary.followPaused ?? null,
    active: summary.active,
    pinned: summary.pinned,
    home,
    // The saved notice decides whether one is pending (gone at once after "Keep current"
    // or a pick) and when; the full view's figures are the latest decision's.
    homeNotice:
      summary.homeNotice === undefined
        ? (view.homeNotice ?? null)
        : summary.homeNotice &&
          (view.homeNotice?.model === summary.homeNotice.model &&
          view.homeNotice.from === summary.homeNotice.from
            ? {
                ...view.homeNotice,
                at: summary.homeNotice.at,
                until: summary.homeNotice.until,
              }
            : summary.homeNotice),
    action: summary.action ?? view.action,
    reason: summary.reason ?? view.reason,
    watchdog: summary.watchdog
      ? {
          darkSince: summary.watchdog.darkSince,
          reason: summary.watchdog.reason,
          windowSeconds: view.watchdog?.windowSeconds ?? null,
          attempts: view.watchdog?.attempts ?? null,
          nextAt: view.watchdog?.nextAt ?? null,
        }
      : view.watchdog && { ...view.watchdog, darkSince: null },
    recovery: summary.recovery
      ? {
          ...summary.recovery,
          interrupted: view.recovery?.interrupted ?? false,
        }
      : null,
    excursion: ex
      ? {
          ...(view.excursion?.target === ex.target
            ? view.excursion
            : {
                from: null,
                reason: null,
                maxMinutes: null,
                endedAt: null,
              }),
          target: ex.target,
          startedAt: ex.startedAt,
          predictedUsdPerHour: ex.predictedUsdPerHour,
          realizedUsdPerHour: ex.realizedUsdPerHour,
          endReason: ex.endReason,
          kind:
            ex.kind ??
            (view.excursion?.target === ex.target ? view.excursion.kind : null),
          ...(ex.kind === TRIAL_KIND
            ? {
                from:
                  ex.from ??
                  (view.excursion?.target === ex.target
                    ? view.excursion.from
                    : null),
                maxMinutes: ex.maxMinutes ?? null,
                until: ex.until ?? null,
              }
            : {}),
          ...(ex.kind === RULE_KIND
            ? {
                from:
                  ex.from ??
                  (view.excursion?.target === ex.target
                    ? view.excursion.from
                    : null),
                rule:
                  ex.rule ??
                  (view.excursion?.target === ex.target
                    ? (view.excursion.rule ?? null)
                    : null),
              }
            : {}),
        }
      : null,
    // The 3-second summary says who decides ({mode, allowed}); the weighing-a-switch watch only
    // comes with the 30-second view, so it is kept while the mode is the one it was read in.
    ...(summary.rules !== undefined
      ? {
          rules:
            summary.rules &&
            ({
              ...summary.rules,
              ...(summary.rules.mode === 'manager' &&
              view.rules?.mode === 'manager' &&
              view.rules.watch !== undefined
                ? { watch: view.rules.watch }
                : {}),
            } satisfies ManagerRules),
        }
      : {}),
    // No arming in a summary without a fresh decision: keep the view's.
    arming:
      summary.at == null
        ? view.arming
        : armed
          ? {
              ...armed,
              ratio:
                view.arming?.model === armed.model ? view.arming.ratio : null,
            }
          : null,
  };
}

/** The manager starts at most this many excursions in any 24 h (excursions.py MAX_PER_DAY). */
export const EXCURSIONS_PER_DAY = 3;

/**
 * Under the manager only excursion starts (and moves to the recommended model, not counted
 * here) count toward the daily move limit (demand_optimizer.py excursion_limit): returns home,
 * restores and older runs don't. `limit` is the lower of "Maximum automatic moves" and the
 * manager's own daily excursion cap.
 */
export function excursionsInDay(
  runs: unknown,
  switchLimit: number,
  now: number,
): { used: number; limit: number } {
  const used = Array.isArray(runs)
    ? runs.filter(
        (run) =>
          record(run) &&
          finite(run.at) &&
          run.at > now - 86400 &&
          run.at <= now &&
          record(run.decision) &&
          run.decision.kind === 'excursion',
      ).length
    : 0;
  return { used, limit: Math.min(switchLimit, EXCURSIONS_PER_DAY) };
}

/** Evidence-armed excursions: true/false, or null when this backend has no such setting yet. */
export function excursionsSetting(
  policy?: Record<string, unknown> | null,
): boolean | null {
  if (!record(policy) || !finite(policy.managerExcursions)) return null;
  return policy.managerExcursions === 1;
}

/**
 * Drop "go to Control → Now" directions when the reader is already there.
 * "…on the Mac" stays: it tells a phone which device to use.
 */
export function withoutCircularHint(value: string | null | undefined): string {
  if (!value) return '';
  // Sentence ends: punctuation followed by whitespace ("0.9.9" stays whole).
  const sentences: string[] = [];
  const end = /[.!?]+\s+/g;
  let start = 0;
  for (let m = end.exec(value); m; m = end.exec(value)) {
    sentences.push(value.slice(start, m.index + m[0].length));
    start = m.index + m[0].length;
  }
  sentences.push(value.slice(start));
  return sentences
    .filter(
      (s) =>
        !/^\s*(open|see|check|go to)\s+(?:control|models|optimizer)\s*→\s*(?:overview|now)\b/i.test(
          s,
        ) || /on the mac/i.test(s),
    )
    .map((s) =>
      s.replace(
        /\s+(?:in|on|from|under)\s+(?:control|models|optimizer)\s*→\s*(?:overview|now)(?!\s+on the mac)/gi,
        '',
      ),
    )
    .join('')
    .trim();
}

/** "Statistics paused · provider is not ready to serve." → "provider is not ready to serve". */
export function pausedReason(detail: string | null | undefined): string | null {
  if (!text(detail)) return null;
  const reason = detail
    .replace(/^\s*statistics paused\s*[·:-]?\s*/i, '')
    .trim()
    .replace(/\.$/, '');
  return reason || null;
}

export const usd = (n: number | null | undefined) =>
  n == null || !Number.isFinite(n)
    ? '—'
    : Math.abs(n) >= 0.1 || n === 0
      ? `${n < 0 ? '−' : ''}$${Math.abs(n).toFixed(2)}`
      : `${n < 0 ? '−' : ''}$${Math.abs(n).toFixed(3)}`;
const signed = (n: number) => `${n >= 0 ? '+' : '−'}${usd(Math.abs(n))}`;

/** Cents as lib/model-pay.ts centsText writes them (kept here: this file has no runtime
 * imports): whole cents from 10¢, one decimal below, "<0.1¢" for a trace. */
const cents = (c: number) =>
  c >= 9.95
    ? `${Math.round(c)}¢`
    : c >= 0.05
      ? `${c.toFixed(1)}¢`
      : c > 0
        ? '<0.1¢'
        : '0¢';
/** A rate as Control writes it (redesign spec §3, pass 2): cents per hour, as Analysis and the
 * home write them ("14¢/h", "8.3¢/h"). */
export const rate = (n: number | null | undefined) =>
  n == null || !Number.isFinite(n)
    ? '—'
    : `${n < 0 ? '−' : ''}${cents(Math.abs(n) * 100)}/h`;
/** A dollar rate written into the backend's words ("$0.202/h vs $0.188/h", "~$0.05/h",
 * "about $0.03–0.09/h") in the same cents, so Control never shows two units. "~" reads "≈". */
export function centsRates(text: string): string {
  return text
    .replace(
      /\$(\d+(?:\.\d+)?)–(\d+(?:\.\d+)?)\/h\b/g,
      (_, a: string, b: string) =>
        `${cents(Number(a) * 100).replace(/¢$/, '')}–${cents(Number(b) * 100)}/h`,
    )
    .replace(
      /(~|≈)?\$(\d+(?:\.\d+)?)\/h\b/g,
      (_, about: string | undefined, d: string) =>
        `${about ? '≈' : ''}${rate(Number(d))}`,
    )
    // The rule trips' sentences say "about $0.052 an hour on X" (native/switch_rules.py): same
    // cents, the 1.63 consistency audit found these passing through in dollars.
    .replace(
      /\$(\d+(?:\.\d+)?) an hour\b/g,
      (_, d: string) => rate(Number(d)),
    );
}

export function duration(seconds: number) {
  return durationText(seconds / 60);
}

export type Tone = 'good' | 'working' | 'attention';
type Label = (id: string) => string;
const same = (id: string) => id;

/** A short title for what the manager is doing now. */
export function managerHeadline(
  view: ManagerView,
  current: string | null | undefined,
  label: Label = same,
  now = Date.now() / 1000,
): { title: string; tone: Tone; kind?: 'hold' } {
  const homeName = view.home ? label(view.home.model) : null;
  if (!view.active) return { title: 'Manager is off', tone: 'attention' };
  if (view.recovery)
    return {
      title: `Recovering after the switch to ${label(view.recovery.failedTarget ?? 'a model')} failed`,
      tone: 'working',
    };
  if (view.watchdog?.darkSince != null)
    return {
      title: `No model ready since ${clock(view.watchdog.darkSince)}`,
      tone: 'attention',
    };
  if (
    view.excursion?.kind === TRIAL_KIND &&
    (!current || view.excursion.target === current)
  )
    // Ending: still under way (Darkbloom finishes the job it is on first), not a done check.
    return {
      title: trialTitle(view, label),
      tone: view.excursion.endReason ? 'working' : 'good',
    };
  if (
    view.excursion?.kind === RULE_KIND &&
    (!current || view.excursion.target === current)
  )
    return { title: ruleTitle(view.excursion, label), tone: 'good' };
  if (view.excursion && (!current || view.excursion.target === current))
    return {
      // The Manager's one-hour trial (explore.py) is the one status while it runs (Oct 30).
      title:
        view.excursion.kind === 'explore'
          ? `Trying ${label(view.excursion.target)} for an hour`
          : `Trying ${label(view.excursion.target)} while the network favours it`,
      tone: 'good',
    };
  if (view.action === 'end-excursion' || view.action === 'return-home')
    return {
      title: `Returning to ${homeName ?? 'the model it ran'}`,
      tone: 'working',
    };
  if (view.action === 'move' && homeName)
    return { title: `Moving to ${homeName}`, tone: 'working' };
  if (view.action === 'excursion' && view.proposal)
    return {
      // Network evidence no longer moves the Manager (retired 1.63): a trip now is the hour's
      // trial or your own switch rule (Oct 30: the trial read "on network evidence").
      title:
        view.proposal.kind === 'explore'
          ? `Starting a one-hour trial of ${label(view.proposal.target)}`
          : `Moving to ${label(view.proposal.target)}`,
      tone: 'working',
    };
  if (view.retryAt != null && view.retryAt > now)
    return {
      title: `Waiting to retry at ${clock(view.retryAt)}`,
      tone: 'working',
    };
  if (view.home?.failedAt != null)
    return {
      title: `Your pick ${homeName} could not be restored`,
      tone: 'attention',
    };
  if (view.homeNotice && !view.pinned)
    return {
      title: `Switching to ${label(view.homeNotice.model)} at ${clock(view.homeNotice.until)}`,
      tone: 'good',
    };
  if (!view.home) return { title: 'Holding the current model', tone: 'good' };
  if (current && view.home.model !== current)
    return {
      title: `Waiting to ${followsRecommended(view) ? 'move' : 'return'} to ${homeName}`,
      tone: 'working',
    };
  return {
    title: heldPick(view)
      ? `Holding your pick, ${homeName}`
      : `Holding ${homeName}`,
    tone: 'good',
    kind: 'hold',
  };
}

/** The backend's own sentence for what is happening and why, in the glossary's words: model ids
 * as display names ("Holding home model Gemma 4 26B", with `label`) and "per ready hour" as "/h"
 * (Andrew, Oct 6). native/manager.py still writes the raw form. */
export function managerSentence(
  view: ManagerView,
  label?: Label,
  ids: (string | null | undefined)[] = [],
): string {
  const dark = view.watchdog?.darkSince != null || !!view.recovery;
  return glossaryText(
    withoutCircularHint(
      (dark && view.watchdog?.reason) ||
        view.reason ||
        view.watchdog?.reason ||
        '',
    ),
    label,
    [
      ...ids,
      view.home?.model,
      view.excursion?.target,
      view.excursion?.from,
      view.recovery?.failedTarget,
      view.recovery?.previous,
    ],
  );
}

/** A backend sentence with raw model ids replaced by display names and "per ready hour" as
 * "/h". Only id-like strings (a hyphen, slash or digit, 6+ characters) are replaced
 * Beta 56's Python (guardian/b56-glossary) already writes display
 * names and "/h", so this then changes nothing; it stays for older backends, peers on an older
 * version and the "Loading <id>" event lines Python keeps on purpose. */
export function glossaryText(
  text: string,
  label?: Label,
  ids: (string | null | undefined)[] = [],
): string {
  let out = centsRates(text.replace(/ per ready hour\b/g, '/h'));
  if (!label) return out;
  // The same rule as lib/model-label.ts labelIds (kept here: this file has no runtime imports).
  const known = [...new Set(ids)]
    .filter(
      (id): id is string =>
        !!id && id.length >= 6 && /[-/\d]/.test(id) && label(id) !== id,
    )
    .sort((a, b) => b.length - a.length);
  for (const id of known) {
    const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    out = out.replace(
      new RegExp(`(^|[^\\w./-])${escaped}(?![\\w-]|\\.\\w)`, 'g'),
      (_, before: string) => before + label(id),
    );
  }
  return out;
}

/** Sources a person set (native/manager.py PIN_SOURCES + CHOSEN_SOURCE): your pick. */
const PICK_SOURCES: readonly string[] = ['manual', 'external', 'chosen'];
/** The Manager runs a model you picked (never switched away from), not Recommended. */
export function heldPick(view: ManagerView): boolean {
  return view.pinned || PICK_SOURCES.includes(view.home?.source ?? '');
}

/** The Running row's second line: why the Manager runs this model (never "home": Andrew,
 * Oct 29). */
export function homeSource(home: ManagerHome | null, pinned: boolean): string {
  if (!home) return 'Not chosen yet';
  if (home.source === 'external')
    return 'Changed outside BloomGauge · kept as your pick';
  if (PICK_SOURCES.includes(home.source ?? '') || pinned)
    return 'Kept running until you change it.';
  if (home.source === 'history')
    return home.usdPerHour != null
      ? `Best paid here · ${rate(home.usdPerHour)}${home.hours != null ? ` over ${Math.round(home.hours)} h` : ''} · last 30 days`
      : 'Best paid here · last 30 days';
  if (home.source === 'network' && home.standIn)
    return `Chosen from Macs most like yours (${classText(home.standIn.cell)})${home.usdPerHour != null ? `: ${rateRange(home.usdPerHour, home.standIn)} estimated for this Mac` : ''} · no public data yet for ${classText(home.standIn.for)}`;
  if (home.source === 'network')
    return home.usdPerHour != null
      ? `Chosen from Macs like yours: ${approx(rate(home.usdPerHour))} on Macs with your chip and memory`
      : 'Chosen from Macs like yours (same chip and memory)';
  if (home.source === 'current')
    return 'The model serving when the Manager started';
  if (home.source === RECOMMENDED_SOURCE) return 'Recommended now';
  if (home.source === 'fit')
    return home.basis === 'network'
      ? 'Fits this Mac · pays best of your downloaded models on Macs like yours'
      : home.basis === 'estimate'
        ? 'Fits this Mac · best starting estimate of your downloaded models'
        : home.basis === 'size'
          ? 'Fits this Mac · the largest of your downloaded models that does'
          : 'A downloaded model that fits this Mac';
  return 'The Manager’s model';
}

/** 'M5 Max|64' → 'M5 Max 64 GB'. */
const classText = (cell: string) => {
  const [name, memory] = cell.split('|');
  if (memory === 'all') return `${name}, any memory`;
  return memory ? `${name} ${memory} GB` : name;
};
/** A stand-in's scaled $/h as its range: "about $0.03–0.09". */
export function usdRange(value: number, s: { low: number; high: number }) {
  const high = usd(value * s.high);
  return `about ${usd(value * s.low)}–${high.replace(/^\$/, '')}`;
}
/** The same range in cents per hour: "about 3.2–9.2¢/h". */
export function rateRange(value: number, s: { low: number; high: number }) {
  return `about ${cents(value * s.low * 100).replace(/¢$/, '')}–${rate(value * s.high)}`;
}

/** "BloomGauge will switch to Gemma 4 26B at 5:40 PM, which pays best on Macs like yours…" */
export function homeNoticeText(notice: HomeNotice, label: Label = same) {
  if (notice.kind === 'fit')
    // The last resort: one plain notice, no $ (native/manager.py notice_text; BK Guardian, Oct 3).
    return `${label(notice.from)} can’t fit this Mac’s memory. The Manager will switch to ${label(notice.model)} at ${clock(notice.until)} unless you keep the current model.`;
  if (notice.standIn) {
    const s = notice.standIn;
    const pays =
      notice.usdPerHour != null
        ? `${rateRange(notice.usdPerHour, s)} estimated for this Mac from ${classText(s.cell)} Macs`
        : `estimated from ${classText(s.cell)} Macs`;
    const here =
      notice.ownUsdPerHour != null
        ? ` ${label(notice.from)} made ${rate(notice.ownUsdPerHour)} here over the last day.`
        : '';
    return `BloomGauge will switch to ${label(notice.model)} at ${clock(notice.until)}, which pays best on Macs most like yours (${pays}; no public data yet for ${classText(s.for)}).${here}`;
  }
  const pays =
    notice.usdPerHour != null
      ? ` (${approx(rate(notice.usdPerHour))}${notice.cell ? ` on ${cellLabel(notice.cell)} Macs` : ''})`
      : '';
  const here =
    notice.ownUsdPerHour != null
      ? ` ${label(notice.from)} made ${rate(notice.ownUsdPerHour)} here over the last day.`
      : notice.currentUsdPerHour != null
        ? ` Macs like yours make ${approx(rate(notice.currentUsdPerHour))} on ${label(notice.from)}.`
        : '';
  return `BloomGauge will switch to ${label(notice.model)} at ${clock(notice.until)}, which pays best on Macs like yours${pays}.${here}`;
}

export type Readiness = {
  state: 'ready' | 'not-ready' | 'stopped' | 'unknown';
  label: string;
  reason: string | null;
  since: number | null;
};

/**
 * Current-model readiness with a concrete reason. Which word wins: Stopped, Loading (BloomGauge's
 * own warm-up), the watchdog's dark time (Not earning since then), paid jobs in the last 10 min
 * (Serving, whatever the warm-up says), a ready warm-up (Serving or Idle), else Not earning with
 * the reason. "Since" only from evidence: the watchdog's dark time, or the first time this view
 * (`seen`) saw Darkbloom's own reading that the model is unloaded ('cold') or loading. A warm-up
 * check that is still waiting is no evidence (B57 report, Oct 8: "Not earning since 10:51 PM
 * (9 h 48 min)" all night on a Mac that was serving, after Darkbloom restarted itself).
 */
export function readiness({
  providerRunning,
  warmup,
  watchdog,
  seen,
  idle = false,
  recentPaidJobs = null,
}: {
  providerRunning: boolean | null | undefined;
  warmup?: { status?: string | null; detail?: string | null } | null;
  watchdog?: ManagerWatchdog | null;
  seen?: number | null;
  /** Warm with a zero Now ¢/h: Idle, not Serving (lib/glossary macStateFromPace, the one Idle
   * test My Macs and the phone use; Andrew, Oct 6). */
  idle?: boolean;
  /** This Mac's paid jobs in the last 10 min (null: unknown): any is Serving, the order My Macs
   * and the phone use (hard state > paid jobs > soft verdict; BK Main, Oct 6). */
  recentPaidJobs?: number | null;
}): Readiness {
  // Glossary state words (Andrew, Oct 6): Serving / Loading / Stopped / Not earning. "Stopped"
  // says it all: no "· Darkbloom is not running" sentence after it.
  if (providerRunning === false)
    return {
      state: 'stopped',
      label: 'Stopped',
      reason: null,
      since: null,
    };
  if (providerRunning == null)
    return {
      state: 'unknown',
      label: 'Waiting for status',
      reason: null,
      since: null,
    };
  const paid =
    recentPaidJobs != null &&
    Number.isFinite(recentPaidJobs) &&
    recentPaidJobs > 0;
  // BloomGauge's own load still says Loading: jobs paid before a switch aren't the new model's.
  if (
    watchdog?.darkSince == null &&
    warmup?.status !== 'warming' &&
    (paid || warmup?.status === 'ready')
  )
    return {
      state: 'ready',
      label: idle && !paid ? IDLE_WORD : 'Serving',
      reason: null,
      since: null,
    };
  const since =
    watchdog?.darkSince ??
    (warmup?.status === 'cold' || warmup?.status === 'warming'
      ? (seen ?? null)
      : null);
  const reason =
    withoutCircularHint(watchdog?.darkSince != null ? watchdog.reason : null) ||
    withoutCircularHint(warmup?.detail) ||
    (warmup?.status
      ? `Readiness check reports “${warmup.status}” with no detail`
      : 'No readiness reading from Darkbloom yet');
  return {
    state: 'not-ready',
    label: warmup?.status === 'warming' ? 'Loading' : 'Not earning',
    reason: reason.replace(/\.$/, ''),
    since,
  };
}

export function clock(at: number) {
  return new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });
}

/** The longest a demand-spike excursion stays (SPIKE_MAX_SECONDS of the lane deleted in 58). */
export const SPIKE_MAX_MINUTES = 4 * 60;

/** Time on an excursion, its limit and predicted vs realized pay. A demand-spike excursion
 * (`spike`) predicts no gain: `predicted` is home's own rate, the bar it must beat. */
export function excursionProgress(
  ex: ManagerExcursion,
  now = Date.now() / 1000,
) {
  const cap = ex.maxMinutes ?? 24 * 60; // the backend's runaway cap (evidence ends it sooner)
  const max = ex.kind === 'spike' ? Math.min(cap, SPIKE_MAX_MINUTES) : cap;
  const elapsed = ex.startedAt != null ? Math.max(0, now - ex.startedAt) : null;
  return {
    elapsed,
    maxSeconds: max * 60,
    left: elapsed != null ? Math.max(0, max * 60 - elapsed) : null,
    predicted: ex.predictedUsdPerHour,
    realized: ex.realizedUsdPerHour,
    spike: ex.kind === 'spike',
  };
}

/** "1.8× what runs", as lib/glossary.ts vsHome() writes it. Local: this file has no runtime imports
 * and several tests load it without a module resolver. */
const timesHome = (ratio: number) =>
  ratio > 0 && ratio < 0.1
    ? '<0.1× what runs'
    : `${(Math.round(ratio * 10) / 10).toFixed(1)}× what runs`;

/** "Qwen 3.8 at 1.8× what runs for 50 min · 5 of 6 ten-minute checks" (the Watching row). */
export function armingText(
  arming: ManagerArming,
  rows: EvidenceRow[] = [],
  label: Label = same,
  now = Date.now() / 1000,
) {
  const ratio =
    arming.ratio ?? rows.find((r) => r.model === arming.model)?.ratio ?? null;
  // vs home as the glossary writes it ("1.8× home"); "looks better" only when no number is known.
  const better = ratio != null ? `at ${timesHome(ratio)}` : 'looks better';
  const time =
    arming.since != null && now >= arming.since
      ? ` for ${duration(now - arming.since)}`
      : '';
  const unit =
    arming.checkSeconds === 3600
      ? 'hourly checks'
      : arming.checkSeconds === 600
        ? 'ten-minute checks'
        : 'checks';
  const checks =
    arming.checks != null && arming.needed != null
      ? ` · ${Math.min(arming.checks, arming.needed)} of ${arming.needed} ${unit}`
      : '';
  return `${label(arming.model)} ${better}${time}${checks}`;
}

/** "2 in 14 days · +$0.31 vs staying home" (the Switch record row; copy cut, Oct 8). The row
 * always shows the record: the evidence lane's own on/off (`ledger.enabled`) went with its
 * switch in 1.63, and "Excursions are off" read as a setting that could not be found. */
export function ledgerText(
  ledger: ManagerLedger,
  homeModel: string | null,
  label: Label = same,
  pinned = false,
) {
  const days = ledger.days ?? 14;
  const count = ledger.count ?? 0;
  const gain =
    count && ledger.gainUsd != null
      ? ` · ${signed(ledger.gainUsd)} vs staying on ${homeModel && !pinned ? label(homeModel) : 'the model it ran'}`
      : '';
  return `${count} in ${days} days${gain}`;
}

/** The Manager card's "Switching" row: who can move this Mac off the model it runs, and the
 * words for opening Manager Switching Rules (the one place that decides it). Null when the
 * backend does not send its rules (older Macs). */
export type SwitchingLine = {
  title: string;
  detail: string;
  /** The link's words; null when nothing needs changing. */
  action: string | null;
};
export function switchingLine(
  rules: ManagerRules | null | undefined,
  homeModel: string | null,
  pinned = false,
  label: Label = same,
  follows = false,
): SwitchingLine | null {
  if (!rules) return null;
  const home = homeModel ? label(homeModel) : 'the model it runs';
  if (pinned)
    return {
      title: 'Paused',
      detail: `You picked ${home}, so no rule moves this Mac off it.`,
      action: null,
    };
  // The Manager runs Recommended; only your own rules still start trips (native/manager.py
  // decide). Standard ('manager') went with the home model in 1.66: an older Mac's reads as Off.
  if (rules.mode !== 'custom' && rules.mode !== 'mine' && rules.mode !== 'both')
    return {
      title: 'Recommended',
      detail:
        'Moves when another model is recommended for 15 min and passes its checks.',
      action: 'Open switching rules',
    };
  return {
    title: 'Your rules',
    detail: rules.allowed
      ? `${rules.allowed} model${rules.allowed === 1 ? '' : 's'} allowed; it leaves ${home} when a rule is met.`
      : `No model is allowed yet, so nothing switches by rule.`,
    action: 'Change',
  };
}

/** The Manager card's "Recommended" row: the model expected pay names now, its range and home
 * beside it (shown only unless you let the Manager run it: `following`). Null without a
 * recommendation. */
export function recommendedLine(
  rec: ManagerRecommended | null | undefined,
  pinned = false,
  label: Label = same,
  following = false,
): { title: string; detail: string; step: StepInput | null } | null {
  if (!rec || rec.usdPerHour == null) return null;
  const step = rec.step;
  const range =
    rec.low != null && rec.high != null
      ? `, ${cents(rec.low * 100).replace(/¢$/, '')}–${rate(rec.high)}`
      : '';
  // With a step the source tag names it; the line keeps the range.
  const basis = step
    ? range
      ? `${range.slice(2)}.`
      : ''
    : `${rec.label ?? 'Estimate'}${range}.`;
  const home = pinned ? 'your pick' : 'what runs';
  if (rec.agrees)
    return {
      title: `${label(rec.model)} ${approx(rate(rec.usdPerHour))}`,
      detail: `${basis ? `${basis} ` : ''}Same as ${home}.`,
      step,
    };
  // Your pick: the Running row right above names it, so only its estimate shows (Oct 30 pass).
  const beside = rec.home
    ? ` ${pinned ? 'Your pick' : `Running (${label(rec.home.model)})`} ${
        rec.home.usdPerHour != null
          ? `${approx(rate(rec.home.usdPerHour))}`
          : 'has no estimate yet'
      }.`
    : '';
  return {
    title: `${label(rec.model)} ${approx(rate(rec.usdPerHour))}`,
    detail: following
      ? `${basis}${beside}`
      : `${basis}${beside} Shown only; the Manager doesn’t switch to it yet.`,
    step,
  };
}

/** The Manager card's Running row while the Manager runs Recommended:
 * the model it runs, its estimate and the model recommended next, if any. */
export function followLine(
  view: ManagerView,
  label: Label = same,
): {
  title: string;
  detail: string;
  next: string | null;
  step: StepInput | null;
} | null {
  const home = view.home;
  if (!home || !followsRecommended(view)) return null;
  const low = home.low != null ? cents(home.low * 100).replace(/¢$/, '') : null;
  const high = home.high != null ? rate(home.high) : null;
  // No range when both ends read the same ("0–0¢/h" said nothing, Oct 30).
  const range =
    low != null && high != null && `${low}¢/h` !== high ? `, ${low}–${high}` : '';
  const lead = view.following?.lead ?? null;
  const name = lead ? label(lead.model) : '';
  return {
    title: `${label(home.model)}${home.usdPerHour != null ? ` ${approx(rate(home.usdPerHour))}` : ''}`,
    detail:
      home.usdPerHour != null
        ? home.step
          ? range
            ? `${range.slice(2)}.`
            : ''
          : `${home.label ?? 'Estimate'}${range}.`
        : 'No estimate yet.',
    step: home.usdPerHour != null ? (home.step ?? null) : null,
    next: view.followPaused
      ? FOLLOW_PAUSED[view.followPaused]
      : !lead
        ? null
        : lead.waiting === 'limit'
          ? `${name} is recommended now. The Manager already moved twice this hour.`
          : lead.waiting === 'back'
            ? `${name} is recommended now. The Manager left it under 30 min ago.`
            : `${name} is recommended now. The Manager moves to it at ${clock(lead.until)} if it stays ahead.`,
  };
}

/** 'M5 Pro|48' → 'M5 Pro 48 GB'; 'M5 Pro|all' → 'M5 Pro, any memory' (native/class_label_cases.json). */
export function cellLabel(cell: string | null | undefined) {
  if (!cell) return 'this Mac’s hardware class';
  const [name, memory] = cell.split('|');
  if (memory === 'all') return `${name}, any memory`;
  return memory ? `${name} ${memory} GB` : name;
}

/** Evidence rows best first, with the home model marked (and present even without a row). */
export function evidenceTable(
  evidence: ManagerEvidence,
  homeModel?: string | null,
) {
  const home = evidence.home ?? homeModel ?? null;
  const rows = [...evidence.rows].sort(
    (a, b) => (b.usdPerHour ?? -1) - (a.usdPerHour ?? -1),
  );
  return rows.map((row) => ({ ...row, home: row.model === home }));
}

const day = (at: number) =>
  new Date(at * 1000).toLocaleDateString([], {
    month: 'short',
    day: 'numeric',
  });

/** "Qwen 3.5 35B: tried Sep 28, paid less than Gemma 4 26B; needs stronger evidence until
 * Oct 12." — what an excursion that lost to home taught the manager about that model. */
export function lessonText(
  lesson: EvidenceLesson,
  homeModel?: string | null,
  label: Label = same,
) {
  const home = lesson.home ?? homeModel ?? null;
  const tried = lesson.triedAt != null ? `tried ${day(lesson.triedAt)}, ` : '';
  const result =
    lesson.code === 'early-exit'
      ? 'ended early, paying less than'
      : 'paid less than';
  return `${label(lesson.model)}: ${tried}${result} ${home ? label(home) : 'the model it left'}; needs stronger evidence until ${day(lesson.until)}.`;
}

/** The latest time automatic control was paused, if it is still paused. */
export function lastPause(
  events: unknown,
): { at: number; model: string | null; detail: string } | null {
  let pause: { at: number; model: string | null; detail: string } | null = null;
  let resumed = -Infinity;
  for (const e of Array.isArray(events) ? events : []) {
    if (!record(e) || !finite(e.at) || !text(e.kind)) continue;
    if (['resumed', 'started'].includes(e.kind))
      resumed = Math.max(resumed, e.at);
    if (e.kind === 'paused' && text(e.detail) && (!pause || e.at > pause.at))
      pause = { at: e.at, model: str(e.model), detail: e.detail };
  }
  return pause && pause.at > resumed ? pause : null;
}

/** Your trial from the model picker (native/manager.py TRIAL_KIND). */
export const TRIAL_KIND = 'manual-trial';
/** A trip your switch rule started (native/switch_rules.py, kind 'rule'). */
export const RULE_KIND = 'rule';

const level = (p: number) =>
  p >= 1 ? String(Number(p.toFixed(1))) : String(Number(p.toFixed(2)));
/** "Your rule: Qwen 3.8 at 1.4, back below 1" (the numbers when the engine sent them). Once the
 * trip is being ended it says so, as the trial's title does, instead of still reading as a rule
 * at work (Oct 24: an ended trip kept the running title for hours). */
export function ruleTitle(ex: ManagerExcursion, label: Label = same): string {
  if (ex.endReason)
    return `Ending your rule’s trip to ${label(ex.target)}${ex.from ? ` · back to ${label(ex.from)}` : ' · then back'}`;
  const r = ex.rule;
  return `Your rule: ${label(ex.target)}${r?.switchAt != null ? ` at ${level(r.switchAt)}` : ''}${r?.backBelow != null ? `, back below ${level(r.backBelow)}` : ''}`;
}

/** The rule-trip banner on the Optimizer card (Mac and phone): what runs and "Go back now", or
 * null without a rule trip. */
export function ruleBanner(
  view: ManagerView | null,
  current: string | null | undefined,
  label: Label = same,
): {
  title: string;
  target: string;
  home: string | null;
  ending: boolean;
} | null {
  const ex = view?.excursion;
  if (!view?.active || !ex || ex.kind !== RULE_KIND) return null;
  if (current && ex.target !== current) return null;
  return {
    title: ruleTitle(ex, label),
    target: ex.target,
    home: ex.from ?? view.home?.model ?? null,
    ending: !!ex.endReason,
  };
}

/** The Manager's mode line with switch rules: '' when the backend has none (older) or none are
 * allowed in "Manager + my rules". */
export function rulesModeText(
  rules: ManagerRules | null | undefined,
  home: string | null,
): string {
  // Manager (beta 58): its default rules are its own, nothing to add; off: no rules.
  if (!rules || rules.mode === 'manager' || rules.mode === 'off') return '';
  if (rules.mode === 'mine')
    return `Only your switch rules move this Mac: BloomGauge leaves ${home ?? 'the model it runs'} when one of them is met and comes back at its return point. The Manager’s own switches are off; it still restores a model that fails.`;
  if (rules.allowed)
    return rules.allowed === 1
      ? 'It also switches when your switch rule is met.'
      : `It also switches when one of your ${rules.allowed} switch rules is met.`;
  return '';
}

/** "Trying Qwen 3.8 · back to Gemma 4 26B at 12:40" (or "until you end it"). */
export function trialTitle(view: ManagerView, label: Label = same): string {
  const ex = view.excursion;
  if (!ex) return '';
  const home = ex.from ?? view.home?.model ?? null;
  const back = home ? ` · back to ${label(home)}` : ' · then back';
  // The switch back waits for the job in flight (Oct 29: 4.5 min with no word why).
  if (ex.endReason)
    return `Ending the trial of ${label(ex.target)}${back} once the current job finishes`;
  return ex.until != null
    ? `Trying ${label(ex.target)}${back} at ${clock(ex.until)}`
    : `Trying ${label(ex.target)} until you end it${home ? ` · then back to ${label(home)}` : ''}`;
}

/** The trial banner on the Optimizer card (Mac and phone), or null without a trial. */
export function trialBanner(
  view: ManagerView | null,
  current: string | null | undefined,
  label: Label = same,
): { title: string; target: string; ending: boolean } | null {
  const ex = view?.excursion;
  if (!view?.active || !ex || ex.kind !== TRIAL_KIND) return null;
  if (current && ex.target !== current) return null;
  return {
    title: trialTitle(view, label),
    target: ex.target,
    ending: !!ex.endReason,
  };
}

/**
 * The Manager card's "Last trip" row in one line (pass 2): "Qwen 3.8 27B · 4.1¢/h over 2 h vs
 * ≈5.2¢/h on Gemma 4 26B" (the model it left) once booked, else "Qwen 3.8 27B · ended at 8:07 PM" ("didn’t load at …" when
 * the load failed). Why it ended is the Manager history's; lastExcursionText has it in full.
 */
export function lastTripLine(
  ex: ManagerExcursion,
  label: Label = same,
): string {
  const name = label(ex.target);
  if (ex.booked && ex.realizedUsdPerHour != null) {
    const span =
      ex.startedAt != null && ex.endedAt != null && ex.endedAt > ex.startedAt
        ? ` over ${duration(ex.endedAt - ex.startedAt)}`
        : '';
    const home =
      ex.homeUsdPerHour == null
        ? ''
        : ex.from
          ? ` vs ${approx(rate(ex.homeUsdPerHour))} on ${label(ex.from)}`
          : ` vs ${approx(rate(ex.homeUsdPerHour))} had it stayed`;
    return `${name} · ${rate(ex.realizedUsdPerHour)}${span}${home}`;
  }
  const at = ex.endedAt != null ? ` at ${clock(ex.endedAt)}` : '';
  if (ex.endCode === 'load-failed') return `${name} · didn’t load${at}`;
  if (ex.endCode === 'interrupted') return `${name} · interrupted${at}`;
  return `${name} · ended${at}`;
}

/**
 * "Qwen 3.8: $0.041/h over 2 h · Gemma 4 26B ~$0.052/h" once booked, else what ended it ("Qwen 3.8
 * ended at 12:40: its 2 hours are up"). The row's label says trial, rule trip or excursion.
 */
export function lastExcursionText(
  ex: ManagerExcursion,
  label: Label = same,
  now = Date.now() / 1000,
): string {
  const name = label(ex.target);
  const span =
    ex.startedAt != null && ex.endedAt != null && ex.endedAt > ex.startedAt
      ? ` over ${duration(ex.endedAt - ex.startedAt)}`
      : '';
  if (ex.booked && ex.realizedUsdPerHour != null) {
    const home =
      ex.homeUsdPerHour != null
        ? ` · ${ex.from ? label(ex.from) : 'staying'} ${approx(rate(ex.homeUsdPerHour))}`
        : '';
    return `${name}: ${rate(ex.realizedUsdPerHour)}${span}${home}`;
  }
  const why = ex.endReason ? centsRates(withoutCircularHint(ex.endReason)) : '';
  // A failed load's reason is a whole sentence ("Qwen 3.8 couldn’t reload (…), so …").
  const sentence = /^[A-Z]/.test(why) && /[.!?]$/.test(why);
  const at = ex.endedAt != null ? ` at ${clock(ex.endedAt)}` : '';
  if (sentence) return `${name} ended${at}. ${why}`;
  const counting =
    ex.endedAt != null &&
    !ex.booked &&
    ex.endCode !== 'load-failed' &&
    ex.endCode !== 'interrupted' &&
    now - ex.endedAt < 15 * 60;
  return `${name} ended${at}${why ? `: ${why.replace(/\.$/, '')}` : ''}.${counting ? ' Pay counted in a few minutes.' : ''}`;
}
