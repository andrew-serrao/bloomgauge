// "Why not earning?" and the Reliability card (Guardian G8, private).
//
// Four sources, each optional:
// - GET /api/guardian/health (native/guardian_verdict.py, G3): Darkbloom's own verdict. A
//   base-reward payment every 5 minutes means the early links of the earning chain held; paid
//   jobs mean the rest held. Also the earning-ready share (SLI) and the dark runs with causes.
//   Several Macs on one account (ledger.accountShared, eligibility 'local'): base-reward rows
//   carry no device, so another Mac's base reward never makes this Mac look eligible; the verdict
//   then judges this Mac by its own verified-ready minutes, and so does this screen.
// - GET /api/guardian/report (native/guardian_report.py): what BloomGauge measures on this Mac
//   for each link (memory pressure as the verdict reads it), what it did, restarts by who, Macs
//   like this one, and who repairs what: "Keep this Mac earning" (G1, guardian_modes.py), "Keep
//   my model loaded" (G2, guardian_idle.py), in their own words.
//   Also Darkbloom's newest self-update (darkbloomUpdate, from G9's records) and whether other
//   Macs lost work at the same time: when this Mac hasn't been counted as ready since, the
//   screen names the update, and waits when the problem is Darkbloom's (Sep 30, 0.9.12).
//   And (1.64) each served model's last day across Darkbloom (`network`, from its public models
//   file): while this Mac wins no requests, link 7 says Darkbloom's label and how busy its
//   machines were (Crowded: few were; Needs machines: the work is there).
// - GET /api/guardian/updates (native/guardian_release_guard.py, G9): standing warnings (the
//   version floor, the macOS 26 → App Attest move, a macOS update that will restart the Mac
//   while FileVault is on), each shown once, on the link it threatens.
// - GET /api/guardian/fit (native/guardian_fit.py, G10): why no model is loaded (or what the
//   loaded one leaves) and a model that fits, for link 5 and its one action ("Try gemma",
//   "Close Chrome (8 GB)"). "Try" is the model controls' own manual switch; G10's Keep my model
//   loaded 'action' (which would turn it on directly) is never used: the screen opens its card.
// - The report's `ports` (native/guardian_ports.py, B13): another AI app beside Darkbloom (Ollama
//   on 11434, its own port: Darkbloom never uses it; they share memory and the graphics chip),
//   shown only while this Mac isn't earning; or another app on the port of Darkbloom's local
//   endpoint (that endpoint is off; earning isn't affected). Named, never acted on.
// The screen walks the chain link by link with measured values; without the verdict it shows
// the local checks and says paid work can't be confirmed; without either it says so. Deliberate
// quiet (a stop, Darkbloom's own schedule or update, sleep) reads as deliberate, never as a
// fault, and its only action is how to start again.
// Words: the screen's own, never Darkbloom's internal terms (the verdict's sentences name the
// coordinator, epochs, trust levels): each link code has its sentence here (Review C S5).
// The feed (T1): what a poll brought, and whether the view is live, paused (frozen at the
// pause), or can't reach the Mac (the last reading, as of its time), is decided here too.

import { stallView } from './stall-recovery';
import {
  IDLE_WORD,
  PAUSE_BYS,
  pauseLine,
  stateLine,
  type PauseBy,
} from './glossary';
import {
  BASE_REWARD_NOTICE_27,
  readBaseOutside,
  statusNotice,
  type BaseOutside,
} from './macos27';
import { ageText } from './age-text';
import { writesNote } from './disk-writes';
import { durationText } from './duration-text';
import { knownModelIds, labelIds } from './model-label';
import { SLOTS_TITLE, rotationText } from './model-slots';
import { servingDuration, type ServingNow } from './serving-now';
import {
  LABEL_TEXT,
  REASON_TEXT,
  readModelFacts,
  type ModelFacts,
} from './network-demand';
import {
  manualBlocker,
  manualConsequence,
  manualPickEffect,
  manualRequest,
  trialLabel,
  trialText,
  validManualControl,
  type ManualControl,
  type ManualRequest,
  type TrialHours,
} from './manual-control';

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown, limit = 600): v is string =>
  typeof v === 'string' && v.length <= limit;
const num = (v: unknown): number | null => (finite(v) ? v : null);
const str = (v: unknown, limit = 600): string | null =>
  text(v, limit) && v ? v : null;
const bool = (v: unknown): boolean | null =>
  typeof v === 'boolean' ? v : null;
const strings = (v: unknown, limit = 12): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => text(x)).slice(0, limit) : [];
const share = (x: unknown) => {
  const n = num(x);
  return n != null && n >= 0 && n <= 1 ? n : null;
};

// ---- /api/guardian/health ----------------------------------------------------------------

export const VERDICT_CODES = [
  'earning',
  'base_only',
  'not_eligible',
  'offline',
  'paused',
  'asleep',
  'unknown',
] as const;
export type VerdictCode = (typeof VERDICT_CODES)[number];

export type Verdict = {
  at: number;
  code: VerdictCode;
  since: number | null;
  /** Awake minutes since `since`. */
  minutes: number | null;
  reasons: string[];
  detail: string;
  model: string | null;
  providerOnline: boolean | null;
  onBattery: boolean | null;
  lastJobAt: number | null;
  /** The account's latest base-reward row: never this Mac's own on a shared account. */
  lastBaseAt: number | null;
  missedEpochs: number;
  /** The first earning-chain link that looks broken here (not_eligible, offline). */
  link: string | null;
  linkDetail: string | null;
  demand: { present: boolean | null; held: boolean | null } | null;
  peers: {
    busy: boolean;
    peers: number | null;
    peerReqPerHour: number | null;
  } | null;
  /** b53 (long requests): this model's normal quiet. `normal`: a base_only spell still within
   * it (Macs like this one aren't busy), so it isn't a problem yet; `usualGapMin`: the model's
   * usual gap between paid jobs; `source`: 'this Mac' or 'Macs like yours' (null: no baseline,
   * today's fixed 15 minutes). */
  quiet: {
    normal: boolean;
    usualGapMin: number | null;
    source: string | null;
  } | null;
  /** b53: Macs like this one loaded on the model get no work either while its demand is high
   * (stall_recovery.class_drought); the Manager moves to a model they get work on. */
  drought: boolean;
  /** Darkbloom 0.9.18: verdict.outside when BK Guardian says base rewards are missing because
   * of macOS ('base-macos27') or App Attest ('base-app-attest'), else null (lib/macos27.ts). */
  baseOutside: BaseOutside | null;
};

/** A base_only spell still within the model's normal quiet (long requests, b53): not a problem
 * yet, so nothing on the screen calls it one. */
export function normalQuiet(v: Verdict | null | undefined): boolean {
  return (
    v?.code === 'base_only' &&
    v.quiet?.normal === true &&
    v.peers?.busy !== true
  );
}

export type DarkRun = {
  start: number;
  end: number;
  minutes: number;
  asleep: boolean;
  ongoing: boolean;
  cause: string;
  confidence: string;
  detail: string;
};

export type HealthWindow = {
  sli: number | null;
  wanted: number | null;
  dark: number | null;
  causes: Record<string, number>;
};

export type GuardianHealth = {
  at: number;
  sli24h: number | null;
  sli7d: number | null;
  verdict: Verdict;
  nextCheckAt: number | null;
  darkRuns: DarkRun[];
  causes7d: Record<string, number>;
  windows: { '24h': HealthWindow | null; '7d': HealthWindow | null };
  /** Darkbloom pays base rewards on this account (Macs under 24 GB get none). */
  baseReward: boolean | null;
  /** Other Macs earn on this account too: base rows carry no device, so they never say this
   * Mac is eligible; its own verified-ready records decide (Review B2). */
  accountShared: boolean;
  /** What makes a minute ready: Darkbloom's base rows, or this Mac's own records. */
  eligibility: 'base' | 'local' | null;
};

const counts = (v: unknown): Record<string, number> =>
  record(v)
    ? Object.fromEntries(
        Object.entries(v).filter(
          ([k, n]) => k.length <= 40 && finite(n) && n >= 0,
        ) as [string, number][],
      )
    : {};

function readWindow(v: unknown): HealthWindow | null {
  if (!record(v)) return null;
  return {
    sli: share(v.sli),
    wanted: num(v.wanted),
    dark: num(v.dark),
    causes: counts(v.causes),
  };
}

function readRun(v: unknown): DarkRun | null {
  if (!record(v) || !finite(v.start) || !finite(v.end) || v.end < v.start)
    return null;
  return {
    start: v.start,
    end: v.end,
    minutes: finite(v.minutes) ? v.minutes : Math.round((v.end - v.start) / 60),
    asleep: v.asleep === true,
    ongoing: v.ongoing === true,
    cause: str(v.cause, 40) ?? 'unknown',
    confidence: str(v.confidence, 20) ?? 'low',
    detail: str(v.detail) ?? '',
  };
}

/** The verdict payload, or null when it is missing or doesn't fit (the screen then uses local
 * checks only). Optional parts that don't fit are dropped, never the whole reply. */
export function readGuardianHealth(value: unknown): GuardianHealth | null {
  if (!record(value) || !finite(value.at) || !record(value.verdict))
    return null;
  const v = value.verdict;
  if (!text(v.code, 40)) return null;
  const code = (VERDICT_CODES as readonly string[]).includes(v.code)
    ? (v.code as VerdictCode)
    : 'unknown';
  const demand = record(v.demand)
    ? { present: bool(v.demand.present), held: bool(v.demand.held) }
    : null;
  const peers =
    record(v.peers) && typeof v.peers.busy === 'boolean'
      ? {
          busy: v.peers.busy,
          peers: num(v.peers.peers),
          peerReqPerHour: num(v.peers.peerReqPerHour),
        }
      : null;
  const quiet = record(v.quiet)
    ? {
        normal: v.quiet.normal === true,
        usualGapMin: num(v.quiet.usualGapMin),
        source: str(v.quiet.source, 40),
      }
    : null;
  const windows = record(value.windows) ? value.windows : {};
  const settlement = record(value.settlement) ? value.settlement : {};
  const ledger = record(value.ledger) ? value.ledger : {};
  const reasons = strings(v.reasons);
  const eligibility =
    ledger.eligibility === 'base' || ledger.eligibility === 'local'
      ? ledger.eligibility
      : null;
  return {
    at: value.at,
    sli24h: share(value.sli24h),
    sli7d: share(value.sli7d),
    verdict: {
      at: finite(v.at) ? v.at : value.at,
      code,
      since: num(v.since),
      minutes: num(v.minutes),
      reasons,
      detail: str(v.detail) ?? '',
      model: str(v.model, 200),
      providerOnline: bool(v.providerOnline),
      onBattery: bool(v.onBattery),
      lastJobAt: num(v.lastJobAt),
      lastBaseAt: num(v.lastBaseAt),
      missedEpochs: finite(v.missedEpochs) ? v.missedEpochs : 0,
      link: str(v.link, 40),
      linkDetail: str(v.linkDetail),
      demand,
      peers,
      quiet,
      drought: record(v.drought),
      baseOutside: readBaseOutside(v.outside),
    },
    nextCheckAt: num(settlement.nextAt),
    darkRuns: (Array.isArray(value.darkRuns) ? value.darkRuns : [])
      .map(readRun)
      .filter((r): r is DarkRun => r !== null)
      .slice(0, 50),
    causes7d: counts(value.causesMinutes),
    windows: {
      '24h': readWindow(windows['24h']),
      '7d': readWindow(windows['7d']),
    },
    baseReward: bool(ledger.baseReward),
    accountShared:
      ledger.accountShared === true ||
      eligibility === 'local' ||
      reasons.includes('account_shared'),
    eligibility,
  };
}

/** Reasons the verdict adds for context before its own (guardian_verdict.verdict): the reason
 * for the code is the one it adds last, with done(). */
const CONTEXT_REASONS = [
  'model_not_loaded',
  'demand_held',
  'peers_busy',
  'demand_fell',
  'account_shared',
];

/** Why the verdict says what it says ('user_stopped', 'darkbloom_updating', 'no_paid_jobs'…). */
export function mainReason(v: Verdict | null): string | null {
  const own = (v?.reasons ?? []).filter((r) => !CONTEXT_REASONS.includes(r));
  return own[own.length - 1] ?? null;
}

/** The verdict's reason for each pause on purpose (native/guardian_verdict.py PAUSE_REASONS;
 * lib/glossary.ts PauseBy says who holds Darkbloom). A pause reads "Paused for power", "Paused by
 * you", "Paused by an add-on" (lib/glossary.ts pauseLine, native/menubar_glance.py PAUSE_WORDS say
 * the same), never "Stopped" (Andrew, Oct 27). */
const PAUSE_REASONS: Readonly<Record<string, PauseBy>> = {
  guardian_paused_battery: 'battery',
  guardian_paused_user: 'user',
  guardian_paused_addon: 'addon',
};
/** The connected link's value for each pause. */
const PAUSE_VALUES: Readonly<Record<PauseBy, string>> = {
  battery: 'Paused on battery',
  user: 'Paused by you',
  addon: 'Held by a Darkbloom add-on',
};
/** The pause that holds Darkbloom: G1's brief says it (`keepEarning.paused`), else the verdict's
 * own reason; null for your own Stop, Darkbloom's schedule and everything that isn't a stop. */
export function pausedBy(
  v: Verdict | null,
  keep: Pick<KeepEarning, 'scope' | 'paused'> | null = null,
): PauseBy | null {
  if (keep?.scope === 'stopped' && keep.paused) return keep.paused;
  const reason = mainReason(v);
  return v?.code === 'paused' && reason && Object.hasOwn(PAUSE_REASONS, reason)
    ? PAUSE_REASONS[reason]
    : null;
}

/** The pressure the verdict judged by, from its own sentence (guardian_verdict.chain_link:
 * "Memory pressure is 0.83; Darkbloom needs below 0.80."), so the screen shows that one
 * number, not a second, newer reading beside it. */
export function verdictPressure(v: Verdict | null): number | null {
  for (const sentence of [v?.linkDetail, v?.detail]) {
    const match = sentence
      ? /Memory pressure is (\d+(?:\.\d+)?)/.exec(sentence)
      : null;
    const value = match ? Number(match[1]) : NaN;
    if (Number.isFinite(value) && value >= 0 && value <= 1) return value;
  }
  return null;
}

// ---- /api/guardian/report ----------------------------------------------------------------

export type ProviderFacts = {
  running: boolean;
  startedAt: number | null;
  version: string | null;
  connection: string | null;
  trustLevel: string | null;
  authorization: string | null;
  authorizationReason: string | null;
  authorized: boolean | null;
  lifecycle: string | null;
  modelSwitch: string | null;
  models: string[];
  warm: string[];
  loading: boolean;
  loadError: string | null;
  busy: boolean;
};
/** One of G5's setup hints (guardian_power.hints: 'update', 'restart', 'lid'). */
export type PowerHint = { id: string | null; text: string };
export type MacFacts = {
  awake: boolean;
  power: 'ac' | 'battery' | 'ups' | null;
  thermal: string | null;
  /** Darkbloom's memory-pressure metric as the verdict reads it; null when it can't be read. */
  memoryPressure: number | null;
  memoryPressureSource: 'darkbloom' | 'vm_stat' | null;
  battery: {
    source: string | null;
    percent: number | null;
    runway: string | null;
    lid: string | null;
    lidSleeps: boolean | null;
    hints: PowerHint[];
  } | null;
};
export type ReportAction = {
  at: number;
  kind: string;
  /** Darkbloom: its own availability schedule stopping or starting it. */
  who: 'bloomgauge' | 'you' | 'darkbloom';
  model: string | null;
  detail: string;
  ok: boolean | null;
  source: 'event' | 'decision';
  code: string | null;
  repeats: number;
};
export const WHO = [
  'bloomgauge',
  'darkbloom',
  'you',
  'mac',
  'unknown',
] as const;
export type Who = (typeof WHO)[number];
export type RestartCounts = Record<
  Who | 'total' | 'switches' | 'repairs',
  number
>;
/** One window of Macs like this one (guardian_report.warmth): the shares are null below its
 * minimums; `hours` and `spanHours` say how much of the window the readings cover. */
export type PeerWindow = {
  /** Hourly rows with readings. */
  hours: number | null;
  /** Hours from the first reading to now, at most the window's length. */
  spanHours: number | null;
  /** The fewest hourly rows a comparison needs (6 for 24 h, 48 for 7 d). */
  minHours: number | null;
  snapshots: number | null;
  peerMacs: number | null;
  peersWarm: number | null;
  selfWarm: number | null;
  selfReady: number | null;
  /** The share of the window's readings that listed this Mac online. */
  selfCoverage: number | null;
};
export const SCOPES = [
  'manager',
  'manual',
  'schedule',
  'autopilot',
  'stopped',
] as const;
export type Scope = (typeof SCOPES)[number];
/** G1 "Keep this Mac earning" in brief (guardian_modes.Guardian.view; TEXT and EXPLAIN there
 * are the copy authority, so `detail`, `explain` and `attention` are shown as they are). */
export type KeepEarning = {
  enabled: boolean;
  /** Who owns the model choice now; 'stopped': a stop of yours or an off-hour of Darkbloom's
   * own availability schedule. */
  scope: Scope | null;
  owner: string | null;
  /** It keeps your model running (it may reload or restart it). */
  keepWarm: boolean;
  autopilot: boolean;
  /** Darkbloom 0.9.15 Autopilot's phase (guardian_modes.AUTOPILOT_POLICY): shadow and waiting
   * change no models; active and paused own them; transitioning and recovering are changing
   * them. null: not enrolled, or an older report. */
  autopilotPhase?: string | null;
  /** The 'stopped' scope of a pause on purpose (native/guardian_pause.py): who holds Darkbloom.
   * null or absent: your own Stop, Darkbloom's schedule, no pause, or an older report. */
  paused?: PauseBy | null;
  detail: string | null;
  explain: string | null;
  /** The keep-warm's current repair line, while it works on one. */
  attention: string | null;
};
/** G2 "Keep my model loaded" in brief (guardian_idle.KeepLoaded.view; REASON, ON and PENDING
 * there are the copy authority). */
export type KeepLoaded = {
  enabled: boolean;
  state: string | null;
  recommended: boolean;
  idleMinutes: number | null;
  detail: string | null;
  reason: string | null;
  recommendation: string | null;
};
/** B13's causes (guardian_ports.CODES), for G11 to reuse: another app on the port of
 * Darkbloom's local endpoint, or another AI app (Ollama, LM Studio) running beside it. */
export const PORT_CAUSES = ['port_in_use', 'other_ai_app'] as const;
export type PortCause = (typeof PORT_CAUSES)[number];
export type PortConflict = {
  code: PortCause;
  /** The app's name as the Mac shows it (lsof's process name); null when it can't be named. */
  name: string | null;
  port: number;
};
/** guardian_ports.PortCheck.check(): 'unknown' when it couldn't look (a timeout, no access). */
export type PortFacts = {
  at: number;
  state: 'clear' | 'found' | 'unknown';
  conflicts: PortConflict[];
  localPort: number | null;
};
export type GuardianReport = {
  at: number;
  provider: ProviderFacts | null;
  mac: MacFacts | null;
  scope: string | null;
  keepEarning: KeepEarning | null;
  keepLoaded: KeepLoaded | null;
  /** Models held at once: Darkbloom holds `slots` of the `selected` models at a time, so they
   * take turns (native/model_slots.py rotation); null when it holds them all, under Autopilot,
   * or in a build without the setting. */
  modelSlots: { slots: number; selected: number } | null;
  /** B13: null when it wasn't needed (Darkbloom stopped, or earning with no local endpoint). */
  ports: PortFacts | null;
  bloomgauge: {
    mode: string | null;
    /** The Manager runs the stall ladder: it holds the home model, never another one. */
    manager: boolean | null;
    detail: string | null;
    stall: unknown;
    /** The ladder's verdict trigger only sends test requests (the Guardian soak). */
    verdictProbeOnly: boolean | null;
    budget: {
      hour: number | null;
      day: number | null;
      limits: { hour?: number; day?: number };
      retryAt: number | null;
      quarantine: { since: number | null; reason: string | null } | null;
    } | null;
    /** The Manager's starved-home trip under way (native starved_excursions.trip_view): it
     * left `home`, which Macs like this one got no work on, for `model`. */
    trip: StarvedTrip | null;
  } | null;
  actions: ReportAction[];
  restarts: { '24h': RestartCounts | null; '7d': RestartCounts | null } | null;
  peers: {
    cell: string;
    now: { online: number; warm: number } | null;
    windows: { '24h': PeerWindow | null; '7d': PeerWindow | null };
  } | null;
  work: {
    model: string | null;
    reqPerHour: number | null;
    percentile: number | null;
    peers: number | null;
    peerMedianReqPerHour: number | null;
    classWork: ClassWork | null;
  } | null;
  /** 1.64: each model this Mac serves, over the last day across Darkbloom (native
   * network_supply_demand.facts); null without a fresh reading. */
  network: NetworkDay[] | null;
  darkbloomUpdate: DarkbloomUpdate | null;
};
export type NetworkDay = ModelFacts & { model: string };
/** Macs like this one over the last 2 h (guardian_report work.classWork, stall_recovery
 * class_work): the share of their windows on this Mac's model without a request (null without
 * enough readings), and the other model dedicated Macs of this cell get most work on (at least
 * 5 Macs averaging 60 requests an hour over an hour or more; null without one). */
export type ClassWork = {
  model: string;
  zeroShare: number | null;
  peers: number | null;
  other: { model: string; reqPerHour: number; macs: number } | null;
};
export type StarvedTrip = {
  model: string;
  home: string | null;
  startedAt: number | null;
};
/** Darkbloom's newest version change (guardian_report.darkbloom_update): 'update' when the new
 * version is newer. othersAffected: other Macs lost work at the same time (the public capacity
 * feed, or Macs like this one); null when there's nothing to judge by. holding: BloomGauge's
 * notice for this update went out in the last night, so it waits by other Macs past 6 h. */
export type DarkbloomUpdate = {
  at: number;
  version: string;
  previous: string | null;
  change: string | null;
  othersAffected: boolean | null;
  holding: boolean;
};

function readProvider(v: unknown): ProviderFacts | null {
  if (!record(v) || typeof v.running !== 'boolean') return null;
  return {
    running: v.running,
    startedAt: num(v.startedAt),
    version: str(v.version, 40),
    connection: str(v.connection, 40),
    trustLevel: str(v.trustLevel, 40),
    authorization: str(v.authorization, 40),
    authorizationReason: str(v.authorizationReason, 120),
    authorized: bool(v.authorized),
    lifecycle: str(v.lifecycle, 40),
    modelSwitch: str(v.modelSwitch, 40),
    models: strings(v.models, 4),
    warm: strings(v.warm, 4),
    loading: v.loading === true,
    loadError: str(v.loadError, 200),
    busy: v.busy === true,
  };
}

function readHint(v: unknown): PowerHint | null {
  if (typeof v === 'string') return str(v) ? { id: null, text: v } : null;
  return record(v) && str(v.text)
    ? { id: str(v.id, 20), text: v.text as string }
    : null;
}

function readMac(v: unknown): MacFacts | null {
  if (!record(v)) return null;
  const power = ['ac', 'battery', 'ups'].includes(v.power as string)
    ? (v.power as MacFacts['power'])
    : null;
  const pressure = share(v.memoryPressure);
  const b = record(v.battery) ? v.battery : null;
  return {
    awake: v.awake === true,
    power,
    thermal: str(v.thermal, 20),
    memoryPressure: pressure,
    memoryPressureSource:
      pressure != null &&
      (v.memoryPressureSource === 'darkbloom' ||
        v.memoryPressureSource === 'vm_stat')
        ? v.memoryPressureSource
        : null,
    battery: b
      ? {
          source: str(b.source, 20),
          percent: num(b.percent),
          runway: str(b.runway, 60),
          lid: str(b.lid, 20),
          lidSleeps: bool(b.lidSleeps),
          hints: (Array.isArray(b.hints) ? b.hints : [])
            .map(readHint)
            .filter((h): h is PowerHint => h !== null)
            .slice(0, 3),
        }
      : null,
  };
}

const port = (v: unknown): number | null =>
  finite(v) && Number.isInteger(v) && v > 0 && v < 65536 ? v : null;

function readPortConflict(v: unknown): PortConflict | null {
  if (!record(v) || !PORT_CAUSES.includes(v.code as PortCause)) return null;
  const at = port(v.port);
  return at == null
    ? null
    : { code: v.code as PortCause, name: str(v.name, 40), port: at };
}

function readPorts(v: unknown): PortFacts | null {
  if (!record(v) || !finite(v.at)) return null;
  const state = ['clear', 'found', 'unknown'].includes(v.state as string)
    ? (v.state as PortFacts['state'])
    : null;
  if (!state) return null;
  const conflicts = (Array.isArray(v.conflicts) ? v.conflicts : [])
    .map(readPortConflict)
    .filter((c): c is PortConflict => c !== null)
    .slice(0, 4);
  return {
    at: v.at,
    // 'found' needs one it can read; an unreadable list is no evidence.
    state: state === 'found' && !conflicts.length ? 'unknown' : state,
    conflicts: state === 'found' ? conflicts : [],
    localPort: port(v.localPort),
  };
}

function readKeepEarning(v: unknown): KeepEarning | null {
  if (!record(v) || typeof v.enabled !== 'boolean') return null;
  return {
    enabled: v.enabled,
    scope: (SCOPES as readonly string[]).includes(v.scope as string)
      ? (v.scope as Scope)
      : null,
    owner: str(v.owner, 20),
    keepWarm: v.keepWarm === true,
    autopilot: v.autopilot === true,
    autopilotPhase: str(v.autopilotPhase, 20),
    paused: (PAUSE_BYS as readonly unknown[]).includes(v.paused)
      ? (v.paused as PauseBy)
      : null,
    detail: str(v.detail),
    explain: str(v.explain),
    attention: str(v.attention),
  };
}

function readKeepLoaded(v: unknown): KeepLoaded | null {
  if (!record(v) || typeof v.enabled !== 'boolean') return null;
  return {
    enabled: v.enabled,
    state: str(v.state, 20),
    recommended: v.recommended === true,
    idleMinutes:
      finite(v.idleMinutes) && v.idleMinutes >= 0 ? v.idleMinutes : null,
    detail: str(v.detail),
    reason: str(v.reason),
    recommendation: str(v.recommendation),
  };
}

function readRestartCounts(v: unknown): RestartCounts | null {
  if (!record(v) || !finite(v.total)) return null;
  const out = { total: v.total } as RestartCounts;
  for (const key of [...WHO, 'switches', 'repairs'] as const)
    out[key] = finite(v[key]) && v[key] >= 0 ? v[key] : 0;
  return out;
}

function readPeerWindow(v: unknown): PeerWindow | null {
  if (!record(v)) return null;
  const count = (x: unknown) => {
    const n = num(x);
    return n != null && n >= 0 ? n : null;
  };
  return {
    hours: count(v.hours),
    spanHours: count(v.spanHours),
    minHours: count(v.minHours),
    snapshots: count(v.snapshots),
    peerMacs: num(v.peerMacs),
    peersWarm: share(v.peersWarm),
    selfWarm: share(v.selfWarm),
    selfReady: share(v.selfReady),
    selfCoverage: share(v.selfCoverage),
  };
}

function readClassWork(v: unknown): ClassWork | null {
  if (!record(v) || !str(v.model, 200)) return null;
  const o = record(v.other) ? v.other : null;
  return {
    model: v.model as string,
    zeroShare: share(v.zeroShare),
    peers: num(v.peers),
    other:
      o && str(o.model, 200) && finite(o.reqPerHour) && finite(o.macs)
        ? { model: o.model as string, reqPerHour: o.reqPerHour, macs: o.macs }
        : null,
  };
}

function readTrip(v: unknown): StarvedTrip | null {
  if (!record(v) || !str(v.model, 200)) return null;
  return {
    model: v.model as string,
    home: str(v.home, 200),
    startedAt: num(v.startedAt),
  };
}

function readUpdate(v: unknown): DarkbloomUpdate | null {
  if (!record(v) || !finite(v.at) || !str(v.version, 40)) return null;
  return {
    at: v.at,
    version: v.version as string,
    previous: str(v.previous, 40),
    change: str(v.change, 20),
    othersAffected: bool(v.othersAffected),
    holding: v.holding === true,
  };
}

function readAction(v: unknown): ReportAction | null {
  if (!record(v) || !finite(v.at) || !text(v.kind, 40) || !text(v.detail))
    return null;
  return {
    at: v.at,
    kind: v.kind,
    who:
      v.who === 'you'
        ? 'you'
        : v.who === 'darkbloom'
          ? 'darkbloom'
          : 'bloomgauge',
    model: str(v.model, 200),
    detail: v.detail,
    ok: bool(v.ok),
    source: v.source === 'decision' ? 'decision' : 'event',
    code: str(v.code, 40),
    repeats: finite(v.repeats) && v.repeats >= 1 ? v.repeats : 1,
  };
}

function readNetwork(v: unknown): NetworkDay[] | null {
  if (!Array.isArray(v)) return null;
  const days = v.flatMap((d) => {
    const facts = readModelFacts(d);
    const model = record(d) ? str(d.model, 200) : null;
    return facts && model ? [{ ...facts, model }] : [];
  });
  return days.length ? days.slice(0, 4) : null;
}

/** facts.modelSlots: fewer models held at once than selected, or null. */
function readRotation(v: unknown): { slots: number; selected: number } | null {
  if (!record(v)) return null;
  const { slots, selected } = v;
  return typeof slots === 'number' &&
    typeof selected === 'number' &&
    Number.isInteger(slots) &&
    Number.isInteger(selected) &&
    slots >= 0 &&
    slots < selected &&
    selected <= 64
    ? { slots, selected }
    : null;
}

/** The report payload, or null when it doesn't fit. Each part is checked on its own. */
export function readGuardianReport(value: unknown): GuardianReport | null {
  if (!record(value) || !finite(value.at)) return null;
  const facts = record(value.facts) ? value.facts : {};
  const bg = record(value.bloomgauge) ? value.bloomgauge : null;
  const budget = bg && record(bg.budget) ? bg.budget : null;
  const quarantine =
    budget && record(budget.quarantine) ? budget.quarantine : null;
  const limits = budget && record(budget.limits) ? budget.limits : {};
  const restarts =
    record(value.restarts) && record(value.restarts.windows)
      ? value.restarts.windows
      : null;
  const peers =
    record(value.peers) && text(value.peers.cell, 60) ? value.peers : null;
  const peerNow = peers && record(peers.now) ? peers.now : null;
  const peerWindows = peers && record(peers.windows) ? peers.windows : {};
  const work = record(value.work) ? value.work : null;
  return {
    at: value.at,
    provider: readProvider(facts.provider),
    mac: readMac(facts.mac),
    scope: str(facts.scope, 20),
    keepEarning: readKeepEarning(facts.keepEarning),
    keepLoaded: readKeepLoaded(facts.keepLoaded),
    modelSlots: readRotation(facts.modelSlots),
    ports: readPorts(facts.ports),
    bloomgauge: bg
      ? {
          mode: str(bg.mode, 32),
          manager: bool(bg.manager),
          detail: str(bg.detail),
          stall: bg.stall ?? null,
          verdictProbeOnly: bool(bg.verdictProbeOnly),
          budget: budget
            ? {
                hour: num(budget.hour),
                day: num(budget.day),
                limits: {
                  ...(finite(limits.hour) ? { hour: limits.hour } : {}),
                  ...(finite(limits.day) ? { day: limits.day } : {}),
                },
                retryAt: num(budget.retryAt),
                quarantine: quarantine
                  ? {
                      since: num(quarantine.since),
                      reason: str(quarantine.reason),
                    }
                  : null,
              }
            : null,
          trip: readTrip(bg.trip),
        }
      : null,
    actions: (Array.isArray(value.actions) ? value.actions : [])
      .map(readAction)
      .filter((a): a is ReportAction => a !== null)
      .slice(0, 20),
    restarts: restarts
      ? {
          '24h': readRestartCounts(restarts['24h']),
          '7d': readRestartCounts(restarts['7d']),
        }
      : null,
    peers: peers
      ? {
          cell: peers.cell as string,
          now:
            peerNow && finite(peerNow.online) && finite(peerNow.warm)
              ? { online: peerNow.online, warm: peerNow.warm }
              : null,
          windows: {
            '24h': readPeerWindow(peerWindows['24h']),
            '7d': readPeerWindow(peerWindows['7d']),
          },
        }
      : null,
    work: work
      ? {
          model: str(work.model, 200),
          reqPerHour: num(work.reqPerHour),
          percentile: num(work.percentile),
          peers: num(work.peers),
          peerMedianReqPerHour: num(work.peerMedianReqPerHour),
          classWork: readClassWork(work.classWork),
        }
      : null,
    network: readNetwork(value.network),
    darkbloomUpdate: readUpdate(value.darkbloomUpdate),
  };
}

// ---- /api/guardian/updates (G9) ---------------------------------------------------------

export type GuardWarning = {
  id: string;
  level: 'problem' | 'warn' | 'info';
  title: string;
  text: string;
  fix: string | null;
};
export type GuardianUpdates = { at: number; warnings: GuardWarning[] };

/** The release guard's standing warnings, or null when the reply doesn't fit. */
export function readGuardianUpdates(value: unknown): GuardianUpdates | null {
  if (!record(value) || !finite(value.at)) return null;
  const warnings = (Array.isArray(value.warnings) ? value.warnings : [])
    .map((w): GuardWarning | null =>
      record(w) &&
      text(w.id, 60) &&
      ['problem', 'warn', 'info'].includes(w.level as string) &&
      text(w.title, 200) &&
      text(w.text, 1000)
        ? {
            id: w.id,
            level: w.level as GuardWarning['level'],
            title: w.title,
            text: w.text,
            fix: str(w.fix, 1000),
          }
        : null,
    )
    .filter((w): w is GuardWarning => w !== null)
    .slice(0, 12);
  return { at: value.at, warnings };
}

/** Which link each release-guard warning threatens (guardian_release_guard: the version floor,
 * runtime_verified in /v1/stats, attest_readiness() and restart_heads_up()); the others
 * (update-available, restart-pending, cli-warning, auto-update-off, mdm-removal-ready) aren't
 * about earning now. */
export const WARNING_LINKS: Record<string, 'power' | 'verified'> = {
  'macos-restart-filevault': 'power',
  'below-minimum': 'verified',
  'runtime-unverified': 'verified',
  'mdm-phase-out': 'verified',
  'app-attest-unavailable': 'verified',
  'app-attest-pending': 'verified',
};
/** The one action a warning asks of the user (its fix is the detail). */
const WARNING_ACTIONS: Record<string, string> = {
  'macos-restart-filevault': 'Install the macOS update yourself',
  'below-minimum': 'Update Darkbloom',
  'runtime-unverified': 'Restart Darkbloom',
  'mdm-phase-out': 'Plan the macOS 27 upgrade',
  'app-attest-unavailable': 'Check App Attest',
  'app-attest-pending': 'Keep the Darkbloom profile',
};
/** G5's hints that say what a G9 warning already says (guardian_power.hints 'update' is
 * restart_heads_up's automatic macOS update with FileVault on): shown once, as the warning. */
const SAME_AS_WARNING: Record<string, string> = {
  update: 'macos-restart-filevault',
};

// ---- /api/guardian/fit (G10) --------------------------------------------------------------

export type GuardianFit = {
  at: number;
  status: {
    code: string;
    cold: boolean;
    title: string;
    detail: string;
    model: string | null;
    freeGB: number | null;
    shortGB: number | null;
    loadError: string | null;
    memoryUsers: { name: string; gb: number }[];
    fileCleanup: string | null;
    /** Its 'action' (turning the setting on directly) is never read: the screen opens the card. */
    keepLoaded: {
      available: boolean;
      enabled: boolean | null;
      state: string | null;
      minutes: number | null;
    } | null;
  };
  recommendation: {
    kind: 'keep' | 'switch' | 'free-memory' | 'none';
    model: string | null;
    title: string;
    reasons: string[];
    tryModel: string | null;
    freeGB: number | null;
    /** Darkbloom's 0.9.12 memory figures and BloomGauge's estimate disagree: G10 judges no
     * fit and suggests nothing (kind 'none'). False when absent (older builds). */
    uncertain: boolean;
  } | null;
  /** G10's own vm_stat reading: the screen's last choice for the one pressure it shows. */
  pressure: number | null;
  /** Darkbloom Autopilot is on (any phase: Darkbloom takes no model changes): no "Try" (G10
   * offers none then). */
  autopilot: boolean;
  peers: { providers: number; cold: number } | null;
};

/** The fit advice, or null when it is missing or doesn't fit. */
export function readGuardianFit(value: unknown): GuardianFit | null {
  if (!record(value) || !finite(value.at) || !record(value.status)) return null;
  const s = value.status;
  if (!text(s.code, 40) || !text(s.title) || !text(s.detail, 2000)) return null;
  const users = (Array.isArray(s.memoryUsers) ? s.memoryUsers : [])
    .filter(
      (u): u is { name: string; gb: number } =>
        record(u) && text(u.name, 120) && !!u.name && finite(u.gb) && u.gb > 0,
    )
    .slice(0, 4);
  const keep = record(s.keepLoaded) ? s.keepLoaded : null;
  const error = record(s.loadError) ? s.loadError : null;
  const cache = record(s.fileCache) ? s.fileCache : null;
  const r = record(value.recommendation) ? value.recommendation : null;
  const kinds = ['keep', 'switch', 'free-memory', 'none'];
  const tryIt =
    r && record(r.tryIt) && text(r.tryIt.model, 200) ? r.tryIt.model : null;
  const mac = record(value.mac) ? value.mac : {};
  const peers = record(mac.peers) ? mac.peers : null;
  return {
    at: value.at,
    status: {
      code: s.code,
      cold: s.cold === true,
      title: s.title,
      detail: s.detail,
      model: str(s.model, 200),
      freeGB: num(s.freeGB),
      shortGB: num(s.shortGB),
      loadError: error ? str(error.message, 400) : null,
      memoryUsers: users,
      fileCleanup: cache ? str(cache.cleanup, 20) : null,
      keepLoaded: keep
        ? {
            available: keep.available === true,
            enabled: bool(keep.enabled),
            state: str(keep.state, 20),
            minutes: finite(keep.policyMinutes) ? keep.policyMinutes : null,
          }
        : null,
    },
    recommendation:
      r && kinds.includes(r.kind as string) && text(r.title)
        ? {
            kind: r.kind as NonNullable<GuardianFit['recommendation']>['kind'],
            model: str(r.model, 200),
            title: r.title,
            reasons: strings(r.reasons, 6),
            tryModel: tryIt,
            freeGB: num(r.freeGB),
            uncertain: r.uncertain === true,
          }
        : null,
    pressure: share(mac.pressure),
    autopilot: mac.autopilot === true,
    peers:
      peers &&
      finite(peers.providers) &&
      finite(peers.cold) &&
      peers.providers > 0
        ? { providers: peers.providers, cold: peers.cold }
        : null,
  };
}

const gbText = (value: number) =>
  value >= 10 ? `${Math.round(value)}` : `${Math.round(value * 10) / 10}`;

// ---- formatting --------------------------------------------------------------------------

export type Fmt = {
  now: number;
  /** A time of day ('7:12 AM'), with the weekday when it isn't today. */
  clock: (at: number) => string;
  /** A model's short name. */
  model: (id: string) => string;
};

/** 94%; one decimal from 99% up so a near-perfect week doesn't read as 100%. */
export function percentText(share: number | null | undefined): string {
  if (share == null || !Number.isFinite(share)) return '—';
  const p = share * 100;
  if (p >= 99 && p < 100) return `${Math.floor(p * 10) / 10}%`;
  return `${Math.round(p)}%`;
}

export { durationText };

/** 'just now', '45s ago', '12 min ago', '5 h ago', '3 days ago': lib/age-text.ts ageText inside a
 * sentence (lower case), '—' without a time. */
export function agoText(at: number | null | undefined, now: number): string {
  if (at == null || !Number.isFinite(at)) return '—';
  return ageText(Math.min(at, now), now).replace(/^Just now$/, 'just now');
}

/** Darkbloom's base reward needs memory pressure under this, at its own check. */
const PRESSURE_LIMIT = 0.8;
const PRESSURE_CLOSE = 0.75;
/** Memory pressure in two decimals; just under the limit never reads as "0.80". */
export function pressureText(pressure: number): string {
  const shown = pressure.toFixed(2);
  return pressure < PRESSURE_LIMIT && shown === '0.80' ? '0.79' : shown;
}
/** guardian_verdict.chain_link's words when it can't read the pressure. */
export const PRESSURE_UNREADABLE = 'Can’t read memory pressure.';

/** A request, never a "probe": 'probe' → 'test request' with its case and plural. */
const request = (word: string) =>
  `${word[0] === 'P' ? 'T' : 't'}est request${/s$/i.test(word) ? 's' : ''}`;

/** Plain words in lines BloomGauge and Darkbloom wrote (older activity rows, G1's, G9's and
 * G10's sentences): Darkbloom's background service, never its "launch agent"; a test request,
 * never a "probe" ("probe-only" is "test-only", Review C N16); commands without backticks
 * (the phone shows them as they are); and, as a safety net, none of Darkbloom's internal terms
 * (its coordinator, epochs, codes such as self_signed or runtime_verified). */
export function plain(value: string): string {
  return value
    .replace(/`/g, '')
    .replace(/\b(L|l)aunch agent\b/g, (_, l: string) =>
      l === 'L' ? 'Background service' : 'background service',
    )
    .replace(/\b(P|p)robe-only\b/g, (_, p: string) =>
      p === 'P' ? 'Test-only' : 'test-only',
    )
    .replace(
      /(^|[^\w-])(probes?)(?![\w-])/gi,
      (_, before: string, word: string) => before + request(word),
    )
    .replace(/\bits coordinator\b/g, 'its network')
    .replace(/\b(?:[Tt]he )?[Cc]oordinator\b/g, 'Darkbloom’s network')
    .replace(/\bepochs\b/gi, '5-minute checks')
    .replace(/\bepoch\b/gi, '5-minute check')
    .replace(/\bverdict\b/gi, 'check')
    .replace(/\bruntime[-_ ]verified\b/gi, 'verified')
    .replace(/\bself[-_]signed\b/gi, 'verification pending')
    .replace(/\bSLI\b/g, 'ready share')
    .replace(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/gi, codeWords);
}

/** A code of Darkbloom's in words: 'app_attest_qualification_required' → 'App Attest
 * qualification required'. */
export function codeWords(code: string): string {
  return code
    .replace(/_/g, ' ')
    .replace(/\bapp attest\b/gi, 'App Attest')
    .replace(/\bmdm\b/gi, 'MDM');
}

const TRUST: Record<string, string> = {
  hardware: 'hardware checked',
  self_signed: 'verification pending',
  none: 'not verified yet',
};
const PATHS: Record<string, string> = {
  app_attest: 'App Attest',
  legacy: 'Darkbloom profile (MDM)',
  self_route: 'your own requests only',
  none: 'not cleared to serve',
};

// ---- the earning chain -------------------------------------------------------------------

export const LINKS = [
  ['power', 'Powered and awake'],
  ['connected', 'Connected to Darkbloom'],
  ['taking', 'Taking new work'],
  ['verified', 'Verified'],
  ['model', 'Model loaded'],
  ['measured', 'Measured recently'],
  ['wins', 'Winning requests'],
  ['paid', 'Jobs paid'],
] as const;
export type LinkId = (typeof LINKS)[number][0];
/** 'todo': a step not reached yet while Darkbloom isn't set up (pass 3, notSetUpChain): neutral,
 * never a fault. */
export type LinkState =
  | 'ok'
  | 'warn'
  | 'broken'
  | 'unknown'
  | 'paused'
  | 'todo';
export type ChainLink = {
  id: LinkId;
  label: string;
  state: LinkState;
  /** The measured value, in a few words. */
  value: string;
  /** Why it matters, or Darkbloom's own words. */
  note: string | null;
  /** What BloomGauge did about it. */
  did: string | null;
  /** What happens next, and when. */
  next: string | null;
  /** Darkbloom's own reason, in words (a small "Darkbloom says:" line). */
  says: string | null;
  /** 58 copy cut: the longer explanation behind the link's ⓘ (absent when there is none). */
  more?: string;
  /** Release-guard warnings about this link (fix left out when it is the screen's action), and
   * B13's named causes (their `id`: a PortCause). */
  warnings: {
    id?: PortCause;
    level: GuardWarning['level'];
    title: string;
    text: string;
    fix: string | null;
  }[];
};
/** Screens (or cards) a fix opens: components/dashboard/app-navigation ScreenTarget. */
export type Screen = 'now' | 'now#controls' | 'processes' | 'help#feedback';
/** Cards on Control → Now a fix opens, scrolled into view (their element ids). */
export const TARGETS = {
  'keep-earning': 'guardian-keep-earning',
  'keep-loaded': 'guardian-keep-loaded',
  'pause-on-battery': 'guardian-battery-pause',
} as const;
export type Target = keyof typeof TARGETS;
export type UserAction = {
  label: string;
  detail: string;
  /** Open this screen for the fix (a card there: nothing changes until you change it). */
  screen: Screen | null;
  /** The card on that screen, scrolled into view (Review C S12). */
  target?: Target;
  /** Or do it from here, confirmed first: the model controls' manual switch (G10's "Try it"),
   * or a restart through the stall ladder's own path and the restart budget (restartAnswer). */
  run?: { kind: 'switch' | 'restart'; model: string; trialHours?: TrialHours };
};
/** "Try X for 1 h" (Andrew, Oct 8: the trial wherever people switch): the same trial as
 * Control → Now's "Try for 1 h", back to the model running now after. */
export const WHY_TRIAL_HOURS: TrialHours = 1;
export const SCREEN_BUTTONS: Record<Screen, string> = {
  now: 'Open Models',
  'now#controls': 'Open Model controls',
  processes: 'Open Processes',
  'help#feedback': 'Help & feedback',
};
const TARGET_BUTTONS: Record<Target, string> = {
  'keep-earning': 'Open Keep this Mac earning',
  'keep-loaded': 'Open Keep my model loaded',
  'pause-on-battery': 'Open Pause on battery',
};
/** The "Your move" button that opens the fix's screen (or card), or null for none. */
export function actionButton(action: UserAction): string | null {
  if (!action.screen) return null;
  return action.target
    ? TARGET_BUTTONS[action.target]
    : SCREEN_BUTTONS[action.screen];
}
export type ChainView = {
  tone: 'good' | 'warn' | 'bad' | 'neutral';
  headline: string;
  summary: string;
  /** Darkbloom's verdict was available. */
  verdict: boolean;
  /** 58 copy cut: the longer explanation behind the verdict's ⓘ (absent when there is none). */
  more?: string;
  links: ChainLink[];
  /** The one thing to do when the fix is the user's. */
  action: UserAction | null;
  /** BloomGauge's status line right now. */
  bloomgauge: string | null;
  /** What BloomGauge did lately (newest first). */
  recent: {
    at: number;
    text: string;
    who: ReportAction['who'];
    ok: boolean | null;
  }[];
  /** A quiet spell (ready, no paid job): the screen's "Your move" when there is no fix
   * (yourMove, pass 3). */
  quiet: boolean;
};

/** "Your move" when the chain has no fix of its own (pass 3, spec §4 Why): in a quiet spell,
 * Test my Mac, which the screen already offers. Null otherwise (the action box says it). */
export const QUIET_MOVE = 'Quiet spells happen. If it lasts, run Test my Mac.';
export function yourMove(chain: Pick<ChainView, 'action' | 'quiet'>) {
  return !chain.action && chain.quiet ? QUIET_MOVE : null;
}

/** The home's answer while Darkbloom isn't set up yet (Overview shows its setup card). */
export const NOT_SET_UP = 'Darkbloom isn’t set up yet';
/** While Darkbloom isn't set up yet (pass 3): the home's answer as the verdict, and every link
 * not reached yet as a neutral 'todo' ("Not yet") with no reasons, never a red ✕ or "Nobody
 * stopped it." for a Mac that never ran Darkbloom. A link that holds (powered and awake) stays.
 * No fix and no status line: the setup card is the one place to act. */
export function notSetUpChain(chain: ChainView): ChainView {
  return {
    tone: 'neutral',
    headline: NOT_SET_UP,
    summary: '',
    verdict: chain.verdict,
    links: chain.links.map((l) =>
      l.state === 'ok'
        ? l
        : {
            id: l.id,
            label: l.label,
            state: 'todo',
            value: 'Not yet',
            note: null,
            did: null,
            next: null,
            says: null,
            warnings: [],
          },
    ),
    action: null,
    bloomgauge: null,
    recent: chain.recent,
    quiet: false,
  };
}

/** 'No model loaded' → 'no model loaded'; names keep their capital. */
export const lowerFirst = (value: string) =>
  /^(Darkbloom|BloomGauge|App Attest|MDM)\b/.test(value)
    ? value
    : value.charAt(0).toLowerCase() + value.slice(1);

const VERIFY_SECONDS = 16 * 60; // a new session is verified within one challenge window
const RECENT_JOB_SECONDS = 15 * 60;
/** A Darkbloom self-update this recent can explain a spell without the base reward (or older,
 * while BloomGauge still waits for Darkbloom after its notice: `holding`, at most a night)... */
const UPDATE_CAUSE_SECONDS = 6 * 3600;
/** ...when the base reward stopped this close to it (two settlements; Sep 30: 40 s before). */
const UPDATE_BASE_SECONDS = 11 * 60;
/** Other Macs lost work at the same update: Darkbloom's problem, so nothing to do here. */
export const UPDATE_DARKBLOOM_SIDE = 'Many Macs affected. Nothing to fix here.';

/** A port reading older than this (the report keeps one for 3 min) is no longer shown. */
const PORTS_FRESH_SECONDS = 10 * 60;

/** B13's named cause in the screen's words: the link's warning (title, text, fix) and the
 * "Your move" action. Darkbloom never uses Ollama's port 11434: the two share memory and the
 * graphics chip. A clash on the local endpoint's port leaves earning alone. */
export function portWords(c: PortConflict): {
  title: string;
  text: string;
  fix: string;
  label: string;
  detail: string;
} {
  if (c.code === 'port_in_use') {
    const who = c.name ?? 'Another app';
    return {
      title: `${who} is using port ${c.port}`,
      text: '',
      fix: `Quit ${c.name ?? 'that app'} or change its port, then restart Darkbloom.`,
      label: `Free port ${c.port}`,
      detail: `Quit ${c.name ?? 'it'} or change its port.`,
    };
  }
  return {
    title: c.name
      ? `Another AI app is running: ${c.name}`
      : 'Another AI app is running',
    text: 'Shares memory and GPU; fewer paid jobs.',
    fix: `Quit ${c.name ?? 'it'} while this Mac earns.`,
    label: `Quit ${c.name ?? 'the other AI app'}`,
    detail: 'Shares memory with Darkbloom; costs paid jobs.',
  };
}

/** The reason words after "Not earning ·" for the first broken link G3 reports
 * (guardian_verdict.chain_link): one or two words, the menu bar's own (native/menubar_glance.py
 * LINK_SHORT, beta 56; glossary, Andrew Oct 6). The sentence lives on Why not earning?. */
export const LINK_SHORT: Record<string, string> = {
  provider_offline: 'not running',
  drained: 'Darkbloom paused',
  coordinator_offline: 'not connected',
  trust: 'not verified',
  model_not_loaded: 'no model',
  memory_pressure: 'memory full',
  thermal: 'too hot',
  unknown: 'not counted',
};
/** 58 copy cut: behind link 6's ⓘ while this Mac is locked out of timed requests. */
export const LOCKED_OUT_MORE =
  'Darkbloom sends timed requests only to Macs it measured in the last 2 minutes, so an idle Mac can stay locked out.';
/** 58 copy cut: behind the verdict's ⓘ for a Mac under 24 GB (no base reward). */
export const NO_BASE_MORE =
  'Darkbloom pays Macs under 24 GB no base reward, so idle time and trouble look alike.';
/** This build has no such check (a 404). */
const UPDATE_TO_CHECK = 'Update BloomGauge to check.';
/** Darkbloom's network, or its earnings feed, is down: nothing to fix on this Mac. */
const DARKBLOOM_SIDE = 'Darkbloom side';

/** Why Darkbloom's earnings (the verdict) are missing: 'absent' (a 404: this BloomGauge has no
 * such check) or 'unavailable' (they can't be read right now). */
export type Gap = 'absent' | 'unavailable';

export type Input = {
  health: GuardianHealth | null;
  report: GuardianReport | null;
  updates?: GuardianUpdates | null;
  fit?: GuardianFit | null;
  /** Why `health` is null (default 'unavailable'; Review C S1). */
  healthGap?: Gap | null;
  /** Darkbloom is working on a request now (the snapshot's provider.servingNow, while the
   * screen is live). A long request pays only when it finishes (benb, Oct 2). */
  serving?: ServingNow | null;
};

/** A quiet verdict whose missing base reward Guardian puts down to macOS or App Attest: the
 * links that say nothing else is broken here. "Not verified" belongs to App Attest only: a Mac
 * below 27 that Darkbloom never verified gets no work at all, so it stays "Not earning". */
const baseNoticeLink = (kind: string, link: string | null) =>
  link === null ||
  link === 'unknown' ||
  (kind === 'app-attest' && link === 'trust');

/** The verdicts a request in flight explains: no paid job yet because one is running. */
const SERVING_EXPLAINS = ['waiting', 'no_paid_jobs', 'no_base_reward'];

/** Darkbloom Autopilot owns the model: a restart or a pick from here would fight it (S3). */
export const AUTOPILOT_MODEL = 'Autopilot manages the models here.';

/** Autopilot enrolled in shadow or waiting (Darkbloom 0.9.15): it changes no models yet, so an
 * idle unload is Darkbloom's ordinary one. BloomGauge sends no model change while Autopilot is
 * on; Darkbloom's own idle policy keeps the model loaded and leaves Autopilot on. */
export const AUTOPILOT_ORDINARY_IDLE =
  'Unloaded while idle; BloomGauge reloads it.';
export const autopilotOrdinary = (phase: string | null | undefined): boolean =>
  phase === 'shadow' || phase === 'waiting';

/** The screen's own words for the first broken link the verdict names (its chain_link
 * sentences say "coordinator", "epoch", trust codes: Review C S5). `pressure`: the number the
 * verdict judged by; `unread`: it couldn't read the memory pressure at all. */
export function linkWords(
  link: string | null,
  pressure: number | null = null,
  unread = false,
): string {
  switch (link) {
    case 'provider_offline':
      return 'Darkbloom isn’t running.';
    case 'drained':
      return 'Darkbloom stopped taking work; needs a restart.';
    case 'coordinator_offline':
      return ''; // the headline says it ("Not earning · not connected")
    case 'trust':
      return 'Not verified yet: no work or base reward.';
    case 'model_not_loaded':
      return 'No model loaded: base reward paused.';
    case 'memory_pressure':
      return pressure != null
        ? `Memory pressure ${pressureText(pressure)} (needs under 0.80).`
        : 'Memory pressure too high (needs under 0.80).';
    case 'thermal':
      return ''; // the headline says it ("Not earning · too hot")
    default:
      return `${unread ? `${PRESSURE_UNREADABLE} ` : ''}Maybe not verified, or connection dropped too often.`;
  }
}

/** The link a verdict sentence names (guardian_verdict.chain_link), for the sentences that come
 * without their code (a shared account's quiet spell). */
const SENTENCES: [RegExp, string][] = [
  [/^Darkbloom is not running/i, 'provider_offline'],
  [/^Darkbloom is drained/i, 'drained'],
  [/not connected to its coordinator/i, 'coordinator_offline'],
  [/has not authorized this Mac/i, 'trust'],
  [/^No model is loaded/i, 'model_not_loaded'],
  [/^Memory pressure is/i, 'memory_pressure'],
  [/thermally critical/i, 'thermal'],
];
const UNREAD = /can’t read this Mac’s memory pressure/i;
export function sentenceLink(sentence: string): string {
  return (
    SENTENCES.find(([pattern]) => pattern.test(sentence))?.[1] ?? 'unknown'
  );
}

/** The stall ladder in a few words: the steps it took this spell, and the next one while it
 * runs. Under the Manager it holds the home model; under Keep this Mac earning it keeps your
 * model (no "Try another model"). A restart the switch checks kept refusing ('unstarted') is
 * said as such. Nothing is promised while the budget holds the restart (said instead), or
 * for a spell the verdict trigger started while it only sends test requests (the Guardian
 * soak: the step it would take is its internal 'shadow'; unknown counts as test-only). */
function stallText(
  report: GuardianReport | null,
  fmt: Fmt,
): { did: string | null; next: string | null } {
  const events = (report?.actions ?? []).filter(
    (a) => a.kind.startsWith('stall-') && a.kind !== 'stall-shadow',
  );
  const snapshot = report?.bloomgauge?.stall ?? null;
  const view = stallView(snapshot, events, fmt.now, {
    manager: report?.bloomgauge?.manager === true,
  });
  if (!view) return { did: null, next: null };
  const snap = record(snapshot) ? snapshot : {};
  const taken = strings(snap.taken);
  const reply = (note?: string) =>
    !note
      ? ''
      : /served/i.test(note)
        ? ' (served)'
        : /fail/i.test(note)
          ? ' (failed)'
          : '';
  const done = view.steps
    .filter((s) => s.state === 'done' && s.at != null)
    .map((s) => {
      const unstarted =
        s.step === 'restart' &&
        (events.some((e) => e.kind === 'stall-unstarted' && e.at === s.at) ||
          (!events.some((e) => e.kind === 'stall-restart' && e.at === s.at) &&
            taken.includes('unstarted') &&
            !taken.includes('restart')));
      return unstarted
        ? `restart failed at ${fmt.clock(s.at!)}`
        : `${lowerFirst(s.label)} at ${fmt.clock(s.at!)}${reply(s.note)}`;
    });
  const upcoming = view.steps.find((s) => s.state === 'upcoming');
  const probeOnly =
    !!str(snap.shadow, 20) ||
    (snap.trigger === 'verdict' &&
      report?.bloomgauge?.verdictProbeOnly !== false);
  const held = snap.held === true ? str(snap.reason) : null;
  const said = done.join('; ');
  return {
    did: said ? `${said.charAt(0).toUpperCase()}${said.slice(1)}.` : null,
    next:
      view.state !== 'active' || !upcoming || probeOnly
        ? null
        : held
          ? `${upcoming.label} waits: ${held}`
          : `${upcoming.label} if it stays idle.`,
  };
}

/** The newest matching BloomGauge action in this spell (from 10 min before it began). */
function lastAction(
  report: GuardianReport | null,
  test: (a: ReportAction) => boolean,
  since: number | null,
  fmt: Fmt,
): string | null {
  const a = (report?.actions ?? []).find(
    (x) => (since == null || x.at >= since - 600) && test(x),
  );
  return a ? `${a.detail.replace(/\.$/, '')} (${fmt.clock(a.at)}).` : null;
}
const SERVICE = /background service|launch agent/i;

/** Who repairs a fault BloomGauge can repair (Darkbloom stopped by nobody, drained, a model
 * unloaded, no work reaching it), from G1 "Keep this Mac earning", in its own words. */
type Fixer = {
  /** 'bloomgauge': it restarts or reloads (the Manager, or Keep this Mac earning in Manual);
   * 'off': Keep this Mac earning is off in Manual, so nothing restarts or reloads your model;
   * 'autopilot': Darkbloom Autopilot owns the models, BloomGauge sends no model commands;
   * null: not known (no G1 in this build, or G1 can't read your model). */
  who: 'bloomgauge' | 'off' | 'autopilot' | null;
  /** What BloomGauge does next. */
  next: string | null;
  /** With it off: open its card (Control → Now). Never the switch itself. */
  action: UserAction | null;
};
function fixer(keep: KeepEarning | null): Fixer {
  const none: Fixer = { who: null, next: null, action: null };
  if (!keep?.scope || keep.scope === 'stopped') return none;
  if (keep.scope === 'manager')
    return { who: 'bloomgauge', next: keep.attention, action: null };
  if (keep.scope === 'autopilot')
    return { who: 'autopilot', next: keep.detail, action: null };
  if (!keep.enabled)
    return {
      who: 'off',
      next: keep.detail,
      action: {
        label: 'Turn on Keep this Mac earning',
        detail:
          keep.explain ??
          'Restarts your model if it stops.',
        screen: 'now',
        target: 'keep-earning',
      },
    };
  if (!keep.keepWarm) return { ...none, next: keep.detail }; // your model is unknown to it
  return {
    who: 'bloomgauge',
    next: keep.attention ?? keep.detail,
    action: null,
  };
}

/** The fix when a model that fits sits unloaded. After an idle unload: Keep my model loaded
 * (its card, never the setting itself: a toggle the user makes there), unless it is on
 * already. It fixes this unload too, whatever Keep this Mac earning says: turned on, it
 * restarts Darkbloom once while the model sits unloaded (guardian_idle; only a stop,
 * Autopilot or the restart budget hold that), and Darkbloom then keeps the model loaded. It is
 * also the advice (prevention) when BloomGauge reloads the model anyway. Its own words when it
 * has them (G2's recommendation and reason; PENDING while it waits for its restart). Keep this
 * Mac earning's card instead when nothing else would reload the model: it is off in Manual and
 * Keep my model loaded is on already, needs a look, isn't in this build, or the model was
 * never loaded (not an idle unload). A model that was never loaded with it on: BloomGauge's
 * own restart loads it. Under Darkbloom Autopilot (G1's or G10's word) nothing here restarts
 * Darkbloom or picks a model: Autopilot decides what is loaded (Review C S3). */
function reloadFix(
  f: Fixer,
  keep: KeepLoaded | null,
  fitKeep: GuardianFit['status']['keepLoaded'],
  idle: boolean,
  autopilot = false,
  ordinary = false,
): { action: UserAction | null; priority: number; next: string | null } {
  const off = { action: f.action, priority: 1, next: f.next };
  const priority = f.who === 'bloomgauge' ? 2 : 1;
  // Shadow or waiting: an ordinary idle unload, which Keep this Mac earning's Guardian loads
  // again by itself (guardian_modes.keep_saved); active or paused: Autopilot's choice (S3).
  const pilot = {
    action: null,
    priority,
    next: ordinary && idle ? AUTOPILOT_ORDINARY_IDLE : AUTOPILOT_MODEL,
  };
  if (!idle) {
    if (f.who === 'off') return off;
    if (autopilot) return pilot;
    return {
      action:
        f.who === 'bloomgauge'
          ? null
          : {
              label: 'Restart Darkbloom',
              detail: 'Stop and Start in Model controls.',
              screen: 'now#controls',
            },
      priority,
      next: f.next,
    };
  }
  const enabled = keep
    ? keep.enabled
    : fitKeep?.available
      ? fitKeep.enabled === true
      : null;
  const state = keep?.state ?? fitKeep?.state ?? null;
  const minutes = keep?.idleMinutes ?? fitKeep?.minutes ?? null;
  if (state === 'error' || state === 'unsupported') {
    if (f.who === 'off') return off;
    return {
      action: {
        label: 'Check Keep my model loaded',
        detail: keep?.detail ?? 'Needs a look in Control → Now.',
        screen: 'now',
        target: 'keep-loaded',
      },
      priority: 2,
      next: f.next,
    };
  }
  if (enabled === false)
    return {
      action: {
        label: 'Turn on Keep my model loaded',
        detail:
          keep?.recommendation ??
          keep?.reason ??
          `Idle unload${minutes ? ` after ${minutes} min` : ''} stops the base reward.`,
        screen: 'now',
        target: 'keep-loaded',
      },
      priority,
      next: f.next,
    };
  if (enabled === true) {
    const waiting = ['pending', 'saving', 'restarting'].includes(state ?? '');
    if (waiting)
      return { action: null, priority, next: keep?.detail ?? f.next };
    if (f.who === 'off') return off;
    return { action: null, priority, next: f.next };
  }
  if (f.who === 'off') return off;
  // Its command ends in a restart, which would fight Autopilot.
  if (autopilot) return pilot;
  // No Keep my model loaded in this build: Darkbloom's own command (guardian_fit's words).
  return {
    action: {
      label: 'Keep the model loaded',
      detail: 'Set Darkbloom’s idle setting to always ready.',
      screen: null,
    },
    priority,
    next: f.next,
  };
}

/** Close the app holding the most memory (G10 names it), else pick a smaller model. */
function closeAction(fit: GuardianFit | null): UserAction | null {
  const s = fit?.status;
  const top = s?.memoryUsers[0] ?? null;
  if (!s || !top) return null;
  const free = s.freeGB ?? fit?.recommendation?.freeGB ?? null;
  return {
    label: `Close ${top.name} (${gbText(top.gb)} GB)`,
    detail:
      free != null
        ? `Free ${gbText(free)} GB, or pick a smaller model.`
        : 'Or pick a smaller model.',
    screen: 'processes',
  };
}

/** G10's "Try it": the model controls' own manual switch (never under Autopilot, whether G1 or
 * G10 says so). */
function tryAction(
  fit: GuardianFit | null,
  fmt: Fmt,
  autopilot = false,
): UserAction | null {
  const r = fit?.recommendation;
  if (!fit || autopilot || fit.autopilot || r?.kind !== 'switch' || !r.tryModel)
    return null;
  // Serving one model alone is a lasting fix (a plain switch); trying another is a trial.
  const alone =
    fit.status.code === 'gemma-mixed' || fit.status.code === 'multi-model';
  return {
    label: alone
      ? `Serve ${fmt.model(r.tryModel)} alone`
      : `Try ${fmt.model(r.tryModel)} for ${trialLabel(WHY_TRIAL_HOURS)}`,
    detail: r.reasons[0] ?? r.title,
    screen: null,
    run: alone
      ? { kind: 'switch', model: r.tryModel }
      : { kind: 'switch', model: r.tryModel, trialHours: WHY_TRIAL_HOURS },
  };
}

/** "Restart Darkbloom" (base reward only): the stall ladder restarts it on its next check,
 * through its own restart path, gates and the restart budget (native StallControl.ask_restart);
 * never a command from the screen. */
export function restartAction(model: string, autopilot = false): UserAction {
  return {
    label: 'Restart Darkbloom',
    detail: autopilot
      ? 'Base reward skips ~1 payment; Autopilot stays on.'
      : 'Often brings paid work back · base reward skips ~1 payment',
    screen: null,
    run: { kind: 'restart', model },
  };
}

/** Darkbloom Autopilot is moving models (transitioning, recovering): nothing to restart now. */
export const autopilotMoving = (phase: string | null | undefined): boolean =>
  phase === 'transitioning' || phase === 'recovering';

/** Its confirmation, before anything is sent. */
export function restartConfirmation(name: string): string {
  return `Restart Darkbloom on ${name}? The base reward skips about one payment. BloomGauge waits if Darkbloom is busy, updating or having a problem on its side.`;
}

/** The reply to a restart request (POST /api/optimizer/control, action 'restart-darkbloom'):
 * taken, or why not in the restart budget's own words ("BloomGauge already restarted Darkbloom
 * 3 times in the last hour, its limit. It can again at 4:12 PM."). */
export function restartAnswer(value: unknown): { ok: boolean; text: string } {
  const r = record(value) && record(value.restart) ? value.restart : null;
  if (r?.ok === true)
    return {
      ok: true,
      text: 'Restarting · base reward skips ~1 payment',
    };
  return {
    ok: false,
    text:
      str(r?.reason) ??
      (record(value) ? str(value.error) : null) ??
      'The restart wasn’t accepted. Try again in a minute.',
  };
}

/** The starved-home line on link 7 (base reward only, Macs like this one on its model not
 * busy): the share of their 2 h without work on it, and the model Macs like it get work on,
 * with "Try" (the model controls' manual switch, confirmed first; under the Manager the pick
 * becomes the model it holds). No Try under Autopilot. null without either figure. */
export function classLine(
  cw: ClassWork,
  fmt: Fmt,
  autopilot = false,
): { note: string; action: UserAction | null } | null {
  const home = fmt.model(cw.model);
  const parts: string[] = [];
  if (cw.zeroShare != null)
    parts.push(
      `Macs like yours on ${home}: no work ${percentText(cw.zeroShare)} of the last 2 h.`,
    );
  const o = cw.other;
  if (o)
    parts.push(
      `${fmt.model(o.model)} on Macs like yours: ${Math.round(o.reqPerHour)} req/h.`,
    );
  if (!parts.length) return null;
  return {
    note: parts.join(' '),
    action:
      o && !autopilot
        ? {
            label: `Try ${fmt.model(o.model)} for ${trialLabel(WHY_TRIAL_HOURS)}`,
            detail: `Macs like yours get work on ${fmt.model(o.model)}.`,
            screen: null,
            run: {
              kind: 'switch',
              model: o.model,
              trialHours: WHY_TRIAL_HOURS,
            },
          }
        : null,
  };
}

/** 1.64: link 7's "Darkbloom says:" line while this Mac wins no requests: the model's last day
 * across Darkbloom (its public models file), in its label's words, how busy its machines were,
 * and the share of requests turned away (with the main reason) from 2%, Darkbloom's own line for
 * a model short of machines. Crowded says the quiet is the network's; Needs machines that the
 * work is there. The verdict's model, else the one model served; null without a fresh reading
 * or a label. */
export function networkLine(
  network: NetworkDay[] | null,
  model: string | null,
  fmt: Fmt,
): string | null {
  const day =
    network?.find((d) => d.model === model) ??
    (!model && network?.length === 1 ? network[0] : null);
  if (!day?.label || day.label === 'insufficient_data') return null;
  const parts = [LABEL_TEXT[day.label]];
  if (day.busy != null)
    parts.push(`${percentText(day.busy)} of its machines busy`);
  if (day.turnedAway != null && day.turnedAway >= 0.02)
    parts.push(
      `${percentText(day.turnedAway)} of requests turned away${day.reason ? ` (${REASON_TEXT[day.reason]})` : ''}`,
    );
  return `${fmt.model(day.model)}, last 24 h: ${parts.join(' · ')}`;
}

/** The Manager's starved-home trip under way, on link 7: what BloomGauge is doing instead of a
 * restart or another model to try (both hidden meanwhile: the trip is that move). */
export function tripLine(trip: StarvedTrip, fmt: Fmt): string {
  return `Trying ${fmt.model(trip.model)}: Macs like yours get work there.`;
}

/** Pick a model that fits: in the model controls, or under Autopilot, in Darkbloom Autopilot
 * (guardian_fit's words). When G10 can't judge a fit (`uncertain`: Darkbloom's memory figures
 * and its estimate disagree), it suggests nothing to try: check what uses memory instead, in
 * G10's words. */
function pickAction(fit: GuardianFit | null, autopilot: boolean): UserAction {
  const r = fit?.recommendation ?? null;
  return autopilot
    ? {
        label: 'Choose a model that fits in Darkbloom Autopilot',
        detail: 'Pick it in Darkbloom Autopilot.',
        screen: null,
      }
    : r?.uncertain
      ? {
          label: 'Check memory',
          detail: r.reasons[0] ?? r.title,
          screen: 'processes',
        }
      : {
          label: 'Pick a model that fits',
          detail: r?.reasons[0] ?? '',
          screen: 'now#controls',
        };
}

/** Link 5 from G10's diagnosis of a Mac with no model loaded (or loading): state, a short value,
 * its explanation, the one fix, and whether a model that fits sits unloaded (`unloaded`: 'idle'
 * after Darkbloom's idle unload, 'fits' when nothing loaded it), whose fix reloadFix decides.
 * null for a loaded model (memory and gemma-mixed are judged with the one pressure the screen
 * shows) and for not-running and drained (links 2 and 3 say it). */
export function fitLink(
  fit: GuardianFit,
  fmt: Fmt,
  autopilot = fit.autopilot,
): {
  state: LinkState;
  value: string;
  note: string | null;
  action: UserAction | null;
  unloaded: 'idle' | 'fits' | null;
} | null {
  const s = fit.status;
  const name = s.model ? fmt.model(s.model) : 'the model';
  const tryIt = tryAction(fit, fmt, autopilot);
  const close = closeAction(fit);
  const pick = pickAction(fit, autopilot || fit.autopilot);
  switch (s.code) {
    case 'busy':
      return {
        state: 'unknown',
        value: `Loading ${name}…`,
        note: null,
        action: null,
        unloaded: null,
      };
    case 'idle-unloaded':
      return {
        state: 'broken',
        value: 'Unloaded while idle',
        note: s.detail || null,
        action: null,
        unloaded: 'idle',
      };
    case 'file-cache':
      return {
        state: 'broken',
        value: 'macOS file cache is in the way',
        note: s.detail,
        action:
          s.fileCleanup === 'ready'
            ? null
            : {
                label: 'Turn on cache cleanup',
                detail: '',
                screen: 'now#controls',
              },
        unloaded: null,
      };
    case 'needs-memory':
      return {
        state: 'broken',
        value:
          s.shortGB != null
            ? `No room for ${name}: ${gbText(s.shortGB)} GB short`
            : `Not enough free memory for ${name}`,
        note: s.detail || null,
        action:
          fit.recommendation?.kind === 'switch'
            ? (tryIt ?? close ?? pick)
            : (close ?? tryIt ?? pick),
        unloaded: null,
      };
    case 'too-big':
      return {
        state: 'broken',
        value: `${name} is too big for this Mac`,
        note: s.detail || null,
        action: tryIt ?? pick,
        unloaded: null,
      };
    case 'load-failed':
      return {
        state: 'broken',
        value: `${name} failed to load`,
        note: s.loadError ?? s.detail,
        action: tryIt ?? pick,
        unloaded: null,
      };
    case 'not-loaded':
      return {
        state: 'broken',
        value: `${name} fits but isn’t loaded`,
        // G10's words advise a restart, which under Autopilot isn't the user's (S3).
        note: autopilot || fit.autopilot ? null : s.detail,
        action: tryIt,
        unloaded: 'fits',
      };
    default:
      return null;
  }
}

/** Every link's state, value and what BloomGauge did, from the verdict (Darkbloom's truth)
 * and the local report (BloomGauge's measurements); either may be missing. */
export function earningChain(
  {
    health,
    report,
    updates = null,
    fit = null,
    healthGap = null,
    serving = null,
  }: Input,
  fmt: Fmt,
  /** lib/macos27.ts BASE_REWARD_NOTICE_27 (the default); tests pass it. */
  notices27 = BASE_REWARD_NOTICE_27,
): ChainView {
  const v = health?.verdict ?? null;
  const code = v?.code ?? null;
  const reason = mainReason(v);
  // Several Macs on this account: the account's base rows never speak for this Mac.
  const shared = !!health?.accountShared;
  const p = report?.provider ?? null;
  const mac = report?.mac ?? null;
  const keep = report?.keepEarning ?? null;
  const scope = keep?.scope ?? report?.scope ?? null;
  const f = fixer(keep);
  // Darkbloom Autopilot, as G1 or G10 sees it: no restart or pick from here (S3).
  const autopilot =
    f.who === 'autopilot' || !!fit?.autopilot || keep?.autopilot === true;
  const running = p ? p.running : (v?.providerOnline ?? null);
  // A new install: no reading of this Mac yet (the verdict's 'no_samples' with no time).
  const fresh =
    code === 'asleep' && reason === 'no_samples' && v?.since == null;
  // Darkbloom pays this Mac: paid jobs of its own, or (one Mac on the account) base rewards.
  const basePaid =
    code === 'earning' ||
    (!shared &&
      (code === 'base_only' ||
        (v?.lastBaseAt != null && fmt.now - v.lastBaseAt <= 11 * 60)));
  // Deliberate quiet: a stop (yours, or Darkbloom's own availability schedule), or Darkbloom
  // updating itself. Never a fault, and the only action is how to start again.
  const paused = code === 'paused' || scope === 'stopped';
  // ...by BloomGauge's pause on battery, your Pause now or a Darkbloom add-on: it ends by
  // itself or in Pause on battery, never with Start Darkbloom.
  const pauseBy = paused ? pausedBy(v, keep) : null;
  const stoppedDetail = keep?.scope === 'stopped' ? keep.detail : null;
  const schedule = /availability (schedule|window)/i.test(stoppedDetail ?? '');
  const updating = code === 'unknown' && reason === 'darkbloom_updating';
  const switching = code === 'unknown' && reason === 'switching';
  const quiet = v?.minutes != null ? durationText(v.minutes) : null;
  // Loaded, no paid job lately: "Idle 23 min" (the menu bar's words).
  const idleLine = quiet ? `${IDLE_WORD} ${quiet}` : IDLE_WORD;
  const held = v?.demand?.held === true && v.demand.present !== false;
  const peersBusy = v?.peers?.busy === true;
  const stall = stallText(report, fmt);
  // The one action: the first fix for something broken now, else the first advisory one.
  let action: UserAction | null = null;
  let rank = 3;
  const act = (a: UserAction | null, priority = 1) => {
    if (a && priority < rank) [action, rank] = [a, priority];
  };
  const links: ChainLink[] = [];
  const add = (
    id: LinkId,
    state: LinkState,
    value: string,
    extra: Partial<
      Pick<ChainLink, 'note' | 'did' | 'next' | 'says'> & { more: string | null }
    > = {},
  ) =>
    links.push({
      id,
      label: LINKS.find(([k]) => k === id)![1],
      state,
      value,
      note: extra.note ?? null,
      did: extra.did ?? null,
      next: extra.next ?? null,
      says: extra.says ?? null,
      ...(extra.more ? { more: extra.more } : {}),
      warnings: [],
    });
  const hints = mac?.battery?.hints ?? [];

  // 1. Powered and awake.
  {
    const b = mac?.battery ?? null;
    const source = b?.source ?? mac?.power ?? (v?.onBattery ? 'battery' : null);
    const level = b?.percent != null ? ` · ${Math.round(b.percent)}%` : '';
    const runway = b?.runway ? ` · ${b.runway} left` : '';
    if (fresh) add('power', 'unknown', 'No readings yet');
    else if (code === 'asleep') {
      // Past tense: the screen is open, so the Mac is awake again. Darkbloom stops idle sleep,
      // on battery too (caffeinate -i); a closed lid, a flat battery or Sleep still sleeps it
      // (S4). A lid that sleeps it is said as guardian_power says it.
      const lid = hints.find((h) => h.id === 'lid')?.text ?? null;
      add(
        'power',
        'paused',
        v?.since ? `Asleep since ${fmt.clock(v.since)}` : 'Asleep',
        {
          note: [
            'A closed lid, flat battery or Sleep stops earning.',
            lid,
          ]
            .filter(Boolean)
            .join(' '),
        },
      );
    } else if (source === 'battery' || source === 'draining') {
      add(
        'power',
        'warn',
        source === 'draining'
          ? `Plugged in, battery draining${level}`
          : `On battery${level}${runway}`,
        {
          note:
            source === 'draining'
              ? 'Charger too weak; sleeps when the battery empties.'
              : 'Sleeps when the battery runs out.',
        },
      );
      act(
        source === 'draining'
          ? {
              label: 'Use a stronger charger',
              detail: '',
              screen: null,
            }
          : {
              label: 'Plug in this Mac',
              detail: '',
              screen: null,
            },
      );
    } else if (source === 'ups')
      // Mains power is out: nothing to fix on the Mac.
      add('power', 'warn', `On UPS power${level}${runway}`, {
        note: 'Stops when the UPS runs out.',
      });
    else if (source === 'ac' || (mac?.awake && mac.power === 'ac'))
      add('power', 'ok', 'On power · awake');
    else if (basePaid || code === 'not_eligible' || code === 'offline')
      add('power', 'ok', 'Awake');
    else add('power', 'unknown', 'No power reading');
  }

  // 2. Connected to Darkbloom.
  {
    const bg = report?.bloomgauge?.detail ?? null;
    if (paused) {
      add(
        'connected',
        'paused',
        schedule
          ? 'Off: Darkbloom’s availability schedule'
          : pauseBy
            ? PAUSE_VALUES[pauseBy]
            : reason === 'user_stopped'
              ? v?.since
                ? `Stopped by you at ${fmt.clock(v.since)}`
                : 'Stopped by you'
              : 'Stopped on purpose',
        {
          note: pauseBy
            ? (stoppedDetail ?? v?.detail ?? null)
            : (stoppedDetail ?? 'Left stopped until you start it.'),
        },
      );
      // Darkbloom's schedule starts it again by itself (its detail says when). Model controls
      // always has Start (Control → Now shows it only with automatic control off: S2);
      // a stop whose drain timed out still runs Darkbloom, so there it is a pick.
      if (pauseBy) {
        // A pause on purpose ends in Pause on battery, not in Model controls (Start there
        // would only end it too). An add-on's hold is the add-on's to end: nothing to do here.
        // On battery, the power link has already named plugging in, which ends it as well.
        if (keep?.paused === 'battery' || keep?.paused === 'user')
          act({
            label: 'Resume now',
            detail: 'Resume now in Pause on battery.',
            screen: 'now',
            target: 'pause-on-battery',
          });
      } else if (!schedule)
        act({
          label: 'Start Darkbloom',
          detail: 'Start it in Model controls.',
          screen: 'now#controls',
        });
    } else if (updating) {
      add('connected', 'paused', 'Darkbloom is updating itself', {
        note: 'Back in a few minutes.',
      });
    } else if (switching && running === false) {
      add('connected', 'unknown', 'Restarting for a model change');
    } else if (
      code === 'offline' ||
      v?.link === 'provider_offline' ||
      running === false
    ) {
      add(
        'connected',
        'broken',
        v?.since && (code === 'offline' || v?.link === 'provider_offline')
          ? `Darkbloom isn’t running (since ${fmt.clock(v.since)})`
          : 'Darkbloom isn’t running',
        {
          // Only when the verdict or G1 says nobody stopped it: never assumed.
          note:
            code === 'offline' || keep
              ? 'Nobody stopped it.'
              : null,
          did:
            lastAction(
              report,
              (a) =>
                ['manager-notice', 'recovered', 'guardian'].includes(a.kind) &&
                SERVICE.test(a.detail),
              v?.since ?? null,
              fmt,
            ) ?? bg,
          next: f.next,
        },
      );
      if (f.who === 'off') act(f.action);
    } else if (
      v?.link === 'coordinator_offline' ||
      (p?.running && p.connection && p.connection !== 'online')
    ) {
      add(
        'connected',
        'broken',
        `Running, not connected${p?.connection ? ` (${p.connection})` : ''}`,
      );
    } else if (p?.running && p.connection === 'online')
      add(
        'connected',
        'ok',
        `Online${p.version ? ` · Darkbloom ${p.version}` : ''}${p.startedAt ? ` · since ${fmt.clock(p.startedAt)}` : ''}`,
      );
    else if (p?.running) add('connected', 'unknown', 'Connecting…');
    else if (basePaid || running) add('connected', 'ok', 'Online');
    else add('connected', 'unknown', 'Not measured');
  }

  // 3. Taking work (running, not drained).
  {
    const drained =
      v?.link === 'drained' ||
      ['drained', 'timedOut'].includes(p?.lifecycle ?? '');
    const switchFailed = ['failed', 'timedOut'].includes(p?.modelSwitch ?? '');
    if (running === false || paused || updating)
      add('taking', 'unknown', '—');
    else if (drained || switchFailed) {
      add(
        'taking',
        'broken',
        switchFailed
          ? 'Blocked after a failed model switch'
          : p?.lifecycle === 'timedOut'
            ? 'Drained: a stop timed out'
            : 'Drained: it isn’t accepting new work',
        {
          note: 'Needs a restart.',
          did: report?.bloomgauge?.detail ?? null,
          next: f.next,
        },
      );
      if (f.who === 'off') act(f.action);
    } else if (p?.running && p.lifecycle === 'draining')
      add('taking', 'unknown', 'Finishing accepted work before a restart');
    else if (p?.running)
      add(
        'taking',
        'ok',
        p.busy ? 'Yes · serving a request now' : 'Yes · not draining',
      );
    else if (basePaid) add('taking', 'ok', 'Yes');
    else add('taking', 'unknown', 'Not measured');
  }

  // 4. Verified.
  {
    const young =
      p?.startedAt != null && fmt.now - p.startedAt < VERIFY_SECONDS;
    const trust = p?.trustLevel ? (TRUST[p.trustLevel] ?? p.trustLevel) : null;
    const path = p?.authorization
      ? (PATHS[p.authorization] ?? p.authorization)
      : null;
    const label = [trust, path].filter(Boolean).join(' · ');
    // Serving: the path only when it says how (App Attest or MDM), never "none".
    const how = [trust, p?.authorization === 'none' ? null : path]
      .filter(Boolean)
      .join(' · ');
    if (running === false || paused || updating)
      add('verified', 'unknown', '—');
    else if (v?.link === 'trust' || (p?.running && p.authorized === false)) {
      if (young && v?.link !== 'trust')
        add(
          'verified',
          'unknown',
          `Being verified (started ${durationText((fmt.now - p!.startedAt!) / 60)} ago)`,
        );
      else
        add('verified', 'broken', `Not verified${label ? `: ${label}` : ''}`, {
          // The screen's words; Darkbloom's own reason (a code) as a small line (S5).
          note: linkWords('trust'),
          says: p?.authorizationReason
            ? codeWords(p.authorizationReason).replace(/^./, (c) =>
                c.toUpperCase(),
              )
            : null,
          did: lastAction(
            report,
            (a) =>
              a.source === 'decision' &&
              ['verifying', 'outage', 'updating'].includes(a.code ?? ''),
            v?.since ?? null,
            fmt,
          ),
        });
    } else if (p?.running && p.authorized)
      add(
        'verified',
        'ok',
        how ? how.charAt(0).toUpperCase() + how.slice(1) : 'Yes',
      );
    else if (basePaid) add('verified', 'ok', 'Yes');
    else add('verified', 'unknown', 'Not measured');
  }

  // 5. Model loaded (and memory under 0.8 at Darkbloom's check). One pressure number: the one
  // the verdict judged by when it names it, else Darkbloom's metric as BloomGauge reads it
  // (daemon-state, or vm_stat with Darkbloom's formula), else G10's own vm_stat reading.
  {
    const pressure =
      verdictPressure(v) ?? mac?.memoryPressure ?? fit?.pressure ?? null;
    const fitCode =
      fit && fit.status.code !== 'unknown' ? fit.status.code : null;
    const cold =
      fit && fitCode && !['not-running', 'drained'].includes(fitCode)
        ? fitLink(fit, fmt, autopilot)
        : null;
    // G10 reads daemon-state every few seconds: when it says a model is loaded, one is (the
    // report's reading is up to 30 s old, the verdict's a minute).
    const fitWarm = !!fitCode && fit!.status.cold === false;
    const noModel =
      !fitWarm &&
      (v?.link === 'model_not_loaded' ||
        (!!p?.running && !paused && p.warm.length === 0));
    const names = (
      p?.running && p.warm.length
        ? p.warm
        : fitWarm && fit!.status.model
          ? [fit!.status.model]
          : v?.model && basePaid
            ? [v.model]
            : []
    )
      .map(fmt.model)
      .join(' + ');
    const did = lastAction(
      report,
      (a) =>
        [
          'recovered',
          'manager',
          'load-failed',
          'failed',
          'guardian',
          'keep-loaded',
        ].includes(a.kind) &&
        a.who === 'bloomgauge' &&
        !SERVICE.test(a.detail),
      v?.since ?? null,
      fmt,
    );
    const fitKeep = fit?.status.keepLoaded ?? null;
    const reload = (idle: boolean) =>
      reloadFix(
        f,
        report?.keepLoaded ?? null,
        fitKeep,
        idle,
        autopilot,
        autopilotOrdinary(keep?.autopilotPhase),
      );
    const memoryLink = v?.link === 'memory_pressure';
    const over = pressure != null && pressure >= PRESSURE_LIMIT;
    if (running === false || paused || updating)
      add('model', 'unknown', '—');
    else if (cold) {
      const fix = cold.unloaded ? reload(cold.unloaded === 'idle') : null;
      add('model', cold.state, cold.value, {
        note: cold.note,
        did,
        next: fix?.next ?? null,
      });
      // Keep this Mac earning off first; then G10's own fix ("Try gemma"); then the reload's.
      if (f.who === 'off') act(fix?.action ?? null, fix?.priority);
      act(cold.action);
      act(fix?.action ?? null, fix?.priority);
    } else if (noModel && p?.loading)
      add(
        'model',
        'unknown',
        `Loading ${p.models.map(fmt.model).join(' + ') || 'the model'}…`,
      );
    else if (noModel) {
      if (p?.loadError) {
        add('model', 'broken', 'No model loaded: it doesn’t fit', {
          note: p.loadError,
          did,
        });
        act(
          autopilot
            ? pickAction(fit, true)
            : {
                label: 'Pick a model that fits',
                detail: 'Not enough free memory for this model.',
                screen: 'now#controls',
              },
        );
      } else {
        // An idle unload or a failed load (the verdict can't tell): the reload is the fix.
        const fix = reload(true);
        add('model', 'broken', 'No model loaded', {
          did,
          next: fix.next,
        });
        act(fix.action, fix.priority);
      }
    } else if (memoryLink || over) {
      // Darkbloom still pays this Mac: at risk at its next check, not broken yet.
      const risk = !memoryLink && basePaid;
      // Never a reading under the limit beside "too full" (a verdict without its number).
      const shown = over ? pressure : null;
      add(
        'model',
        risk ? 'warn' : 'broken',
        shown != null
          ? `Memory pressure ${pressureText(shown)} (Darkbloom needs under 0.80)`
          : 'Memory pressure too high (Darkbloom needs under 0.80)',
        {
          note: risk ? 'Base reward at risk at next check.' : null,
          did,
        },
      );
      act(
        closeAction(fit) ??
          tryAction(fit, fmt, autopilot) ?? {
            label: 'Close memory-heavy apps',
            detail: 'Or pick a smaller model.',
            screen: 'processes',
          },
        risk ? 2 : 1,
      );
    } else if (
      v?.link === 'thermal' ||
      /^critical$/i.test(mac?.thermal ?? '')
    ) {
      add('model', 'broken', 'Too hot (thermal critical)');
      act({
        label: 'Let this Mac cool down',
        detail: 'Earns again once it cools.',
        screen: null,
      });
    } else if (fitCode === 'gemma-mixed' || fitCode === 'multi-model') {
      // G10: gemma beside another model (it may earn less), or several models loaded while
      // memory gets tight (Oct 1): advisory, with "Serve X alone".
      add('model', 'warn', fit!.status.title, { note: fit!.status.detail });
      act(tryAction(fit, fmt, autopilot), 2);
    } else if (names) {
      const close = pressure != null && pressure >= PRESSURE_CLOSE;
      // Darkbloom's own list taking turns (Models held at once below the number selected):
      // named, with the setting as an advisory move (BK Guardian, Oct 2). Never under Autopilot.
      const turns = autopilot ? null : (report?.modelSlots ?? null);
      const pressureNote = close
        ? 'Close to the 0.80 limit.'
        : pressure == null
          ? PRESSURE_UNREADABLE
          : null;
      add(
        'model',
        close ? 'warn' : pressure == null && !basePaid ? 'unknown' : 'ok',
        `${names} · memory pressure ${pressure != null ? pressureText(pressure) : 'unknown'}`,
        {
          note: pressureNote,
        },
      );
      if (turns)
        act(
          {
            label: `Change ${SLOTS_TITLE.toLowerCase()}`,
            detail: rotationText(turns.slots, turns.selected),
            screen: 'now#controls',
          },
          2,
        );
    } else if (basePaid) add('model', 'ok', 'Loaded');
    else add('model', 'unknown', 'Not measured');
  }

  // Release-guard warnings (G9), once each, on the link they threaten. A problem breaks the
  // link; a warning puts it at risk.
  const warned = new Set<string>();
  for (const w of updates?.warnings ?? []) {
    const target = links.find((l) => l.id === WARNING_LINKS[w.id]);
    if (!target) continue;
    warned.add(w.id);
    if (w.level === 'problem' && target.state !== 'broken') {
      target.state = 'broken';
      target.value = w.title;
    } else if (w.level === 'warn' && target.state === 'ok')
      target.state = 'warn';
    const label = WARNING_ACTIONS[w.id];
    const before = action;
    if (label && w.fix)
      act(
        { label, detail: w.fix, screen: null },
        w.level === 'problem' ? 1 : 2,
      );
    target.warnings.push({
      level: w.level,
      title: w.title,
      text: w.text,
      fix: action !== before ? null : w.fix,
    });
  }
  // G5's macOS-update hint when the release guard didn't say it (never both).
  const power = links.find((l) => l.id === 'power')!;
  for (const hint of hints)
    if (hint.id === 'update' && !warned.has(SAME_AS_WARNING.update)) {
      if (power.state === 'ok') power.state = 'warn';
      power.warnings.push({
        level: 'warn',
        title: 'A macOS update will restart this Mac',
        text: hint.text,
        fix: null,
      });
    }

  // 6-8. Measured recently, winning requests, jobs paid: only paid jobs prove these.
  const lastJob = v?.lastJobAt ?? null;
  const recentJob = lastJob != null && fmt.now - lastJob <= RECENT_JOB_SECONDS;
  const work = report?.work ?? null;
  const workText =
    work?.reqPerHour != null && work.peerMedianReqPerHour != null
      ? `${Math.round(work.reqPerHour)} req/h · Macs like yours ${Math.round(work.peerMedianReqPerHour)}`
      : null;
  const upstream = links.some(
    (l) => l.state === 'broken' || l.state === 'paused',
  );
  const waiting =
    upstream ||
    paused || // a stop of yours or Darkbloom's schedule (the verdict's 'paused' too)
    updating ||
    code === 'not_eligible' ||
    code === 'offline' ||
    code === 'asleep';
  const lastPaid = lastJob
    ? `Last paid job ${fmt.clock(lastJob)} (${agoText(lastJob, fmt.now)})`
    : null;
  // A request in flight explains the quiet: Darkbloom measured this Mac and sent it the work,
  // and pays when it finishes. Nothing to fix, and no restart (it would cut the request off).
  const working =
    !!serving &&
    !waiting &&
    (code === 'base_only' ||
      (code === 'unknown' && SERVING_EXPLAINS.includes(reason ?? 'waiting')));
  if (waiting) {
    add('measured', 'unknown', '—');
    add('wins', 'unknown', '—');
    add('paid', 'unknown', lastPaid ?? '—');
  } else if (working) {
    const seconds = Math.max(0, fmt.now - serving!.since);
    add(
      'measured',
      'ok',
      serving!.basis === 'proxy'
        ? 'Likely working on a request now'
        : 'Working on a request now',
    );
    add(
      'wins',
      'ok',
      seconds >= 60
        ? `Running one for ${servingDuration(seconds)}`
        : 'Running one now',
    );
    add(
      'paid',
      'unknown',
      `Paid when it finishes${lastPaid ? ` · ${lowerFirst(lastPaid)}` : ''}`,
    );
  } else if (code === 'earning' || (code !== 'base_only' && recentJob)) {
    add(
      'measured',
      'ok',
      lastJob ? `Served a job ${agoText(lastJob, fmt.now)}` : 'Serving jobs',
    );
    add('wins', 'ok', workText ?? 'Getting paid work');
    add(
      'paid',
      'ok',
      lastJob ? `Last paid job ${fmt.clock(lastJob)}` : 'Paid jobs arriving',
    );
  } else if (code === 'base_only' && !shared) {
    // Within the model's normal quiet (b53): not stuck, and no Restart offered for it.
    const usual = normalQuiet(v);
    const stuck = (held || peersBusy) && !usual;
    add(
      'measured',
      stuck ? 'broken' : 'unknown',
      quiet ? `No request for ${quiet}` : 'No recent request',
      {
        note: stuck
          ? 'Darkbloom sends timed requests only to recently measured Macs.'
          : null,
        more: stuck ? LOCKED_OUT_MORE : null,
        did: stall.did,
        next: stall.next ?? (stuck ? f.next : null),
      },
    );
    // Nothing runs the stall ladder in Manual with Keep this Mac earning off.
    if (stuck && f.who === 'off') act(f.action);
    // Macs like this one on this model aren't busy either (starved home, Oct 1): how little
    // work they get, and the model Macs like it get work on, with its Try.
    // The Manager's starved-home trip under way is that move: its line, no Try and no Restart.
    const trip = report?.bloomgauge?.trip ?? null;
    const cw = !peersBusy ? (work?.classWork ?? null) : null;
    const starved = trip
      ? { note: tripLine(trip, fmt), action: null }
      : cw && (!v?.model || cw.model === v.model)
        ? classLine(cw, fmt, autopilot)
        : null;
    // No other model to try and no stall the ladder is working on: a restart, through
    // BloomGauge's own restart path and limits, while it looks after this model (the Manager,
    // or Keep this Mac earning).
    const model = v?.model ?? (p?.models.length === 1 ? p.models[0] : null);
    if (usual) {
      // Nothing to fix yet: no Restart while the quiet is the model's usual.
    } else if (
      !stuck &&
      !trip &&
      !starved?.action &&
      f.who === 'bloomgauge' &&
      !autopilot &&
      model
    )
      act(restartAction(model), 2);
    // Under Darkbloom Autopilot BloomGauge's own `darkbloom restart` keeps Autopilot on (never a
    // model change): offered whenever Autopilot isn't moving models (native ask_restart).
    else if (
      autopilot &&
      f.who === 'autopilot' &&
      !trip &&
      model &&
      !autopilotMoving(keep?.autopilotPhase)
    )
      act(restartAction(model, true), 2);
    add(
      'wins',
      stuck ? 'broken' : 'unknown',
      // The verdict compares Macs like this one on the same model (N17).
      peersBusy && v?.peers?.peerReqPerHour != null
        ? `None, while Macs like yours${v.model ? ` on ${fmt.model(v.model)}` : ''} get ${Math.round(v.peers.peerReqPerHour)} req/h`
        : held && !usual
          ? `None, while ${v?.model ? fmt.model(v.model) : 'the model'} has demand`
          : (workText ?? 'No requests lately'),
      {
        note: starved?.note ?? null,
        says: networkLine(report?.network ?? null, v?.model ?? null, fmt),
      },
    );
    act(starved?.action ?? null, 2);
    add('paid', 'unknown', lastPaid ?? 'No paid job yet');
  } else {
    // No verdict on paid work to go by (or it can't tell, on a shared account): this Mac's
    // requests against Macs like it (public counters), and the stall ladder if it runs.
    const winning =
      work?.reqPerHour == null
        ? 'unknown'
        : work.reqPerHour >= 1
          ? 'ok'
          : (work.peerMedianReqPerHour ?? 0) >= 5 && (work.peers ?? 0) >= 5
            ? 'broken'
            : 'unknown';
    add('measured', 'unknown', 'Not measured', {
      did: stall.did,
      next: stall.next,
    });
    add('wins', winning, workText ?? 'Not measured', {
      note:
        winning === 'broken'
          ? 'Macs like yours get work; not this one.'
          : null,
      says:
        winning === 'ok'
          ? null
          : networkLine(report?.network ?? null, v?.model ?? null, fmt),
    });
    add('paid', 'unknown', lastPaid ?? '—');
  }

  // B13: another app on the port of Darkbloom's local endpoint (earning isn't affected), or
  // another AI app beside it while this Mac isn't earning (never while it earns: running Ollama
  // on a Mac that earns fine is nobody's business). Named, with the user's move; never acted on.
  const ports = report?.ports ?? null;
  const notEarning =
    (code === 'base_only' && !normalQuiet(v)) ||
    code === 'not_eligible' ||
    (!v &&
      links.some(
        (l) => l.state === 'broken' && (l.id === 'model' || l.id === 'wins'),
      ));
  let rival: PortConflict | null = null;
  if (
    ports &&
    Math.abs(fmt.now - ports.at) <= PORTS_FRESH_SECONDS &&
    running !== false &&
    !paused &&
    !updating
  )
    for (const c of ports.conflicts) {
      const ai = c.code === 'other_ai_app';
      if (ai && !notEarning) continue;
      const memory =
        v?.link === 'memory_pressure' ||
        (mac?.memoryPressure ?? 0) >= PRESSURE_LIMIT;
      const target = links.find(
        (l) => l.id === (ai ? (memory ? 'model' : 'wins') : 'connected'),
      )!;
      const w = portWords(c);
      const before = action;
      if (ai) {
        rival ??= c;
        if (target.state === 'ok') target.state = 'warn';
        act({ label: w.label, detail: w.detail, screen: null }, 2);
      }
      target.warnings.push({
        id: c.code,
        level: 'warn',
        title: w.title,
        text: w.text,
        fix: action !== before ? null : w.fix,
      });
    }

  // Headline: Darkbloom's verdict first; local checks when it's missing.
  const firstBroken = links.find((l) => l.state === 'broken');
  // Darkbloom updated itself lately and hasn't counted this Mac as ready since, while every
  // link here holds (Sep 30: 0.9.12 at 00:02, no base reward until 05:46). On a shared account
  // the base reward isn't this Mac's: its not-ready spell began at the update instead.
  const upd = report?.darkbloomUpdate ?? null;
  const afterUpdate =
    upd &&
    !paused &&
    code === 'not_eligible' &&
    upd.change === 'update' &&
    fmt.now >= upd.at &&
    (fmt.now - upd.at <= UPDATE_CAUSE_SECONDS ||
      (upd.holding && upd.othersAffected === true)) &&
    !firstBroken &&
    (shared
      ? v?.since != null && v.since >= upd.at - UPDATE_BASE_SECONDS
      : v?.lastBaseAt != null &&
        Math.abs(v.lastBaseAt - upd.at) <= UPDATE_BASE_SECONDS)
      ? upd
      : null;
  const darkbloomSide = afterUpdate?.othersAffected === true;
  let tone: ChainView['tone'] = 'neutral';
  let headline = '';
  let summary = '';
  // The verdict's sentences name Darkbloom's internals: the screen says it in its own words.
  const broken = linkWords(
    v?.link ?? null,
    verdictPressure(v),
    UNREAD.test(v?.linkDetail ?? ''),
  );
  // Headlines are the glossary's state line (Andrew, Oct 6): the state word, then one or two
  // reason words, the same as the menu bar; the sentence is the summary below it.
  const stoppedHeadline = () => {
    headline = pauseBy
      ? pauseLine(pauseBy)
      : stateLine('Stopped', reason === 'user_stopped' ? 'by you' : null);
    summary =
      stoppedDetail ??
      (pauseBy
        ? (v?.detail ?? '')
        : reason === 'user_stopped'
          ? 'Stays stopped until you start it.'
          : 'Stopped on purpose; stays stopped.');
  };
  // A shared account's quiet spell: what this Mac's own checks say (the verdict's sentence).
  const detail = v?.detail ?? '';
  const said = /its own checks say: (.*)$/i.exec(detail)?.[1] ?? null;
  const ownChecks = said
    ? linkWords(sentenceLink(said), verdictPressure(v), UNREAD.test(said))
    : UNREAD.test(detail)
      ? PRESSURE_UNREADABLE
      : '';
  // G1 saw a stop the verdict (a minute old at most) doesn't know yet: it reads as a stop.
  switch (paused ? 'paused' : code) {
    case 'earning':
      tone = 'good';
      headline = 'Serving';
      summary = lastJob ? `Last paid job ${fmt.clock(lastJob)}.` : '';
      break;
    case 'base_only':
      if (normalQuiet(v)) {
        // b53: within the model's normal quiet: ready, nothing wrong (BK Main owns this copy).
        headline = idleLine;
        summary = `Ready. ${quiet ? `${IDLE_WORD} ${quiet} is` : 'Waiting spells are'} usual for ${
          v?.model ? fmt.model(v.model) : 'this model'
        }.`;
        break;
      }
      tone = 'warn';
      headline = idleLine;
      summary = `Ready; no paid job for ${quiet ?? 'a while'}.`;
      break;
    case 'not_eligible':
      tone = 'bad';
      if (afterUpdate) {
        headline = stateLine(
          'Not earning',
          darkbloomSide
            ? DARKBLOOM_SIDE
            : (LINK_SHORT[v?.link ?? 'unknown'] ?? LINK_SHORT.unknown),
        );
        summary = `Not eligible since Darkbloom ${afterUpdate.version} update (${fmt.clock(afterUpdate.at)}).${
          darkbloomSide ? ` ${UPDATE_DARKBLOOM_SIDE}` : ''
        }`;
        break;
      }
      headline = stateLine(
        'Not earning',
        LINK_SHORT[v?.link ?? 'unknown'] ?? LINK_SHORT.unknown,
      );
      // A shared account: judged by this Mac's own checks, never the account's base reward.
      summary = (
        shared
          ? `${broken} Not ready${v?.since ? ` since ${fmt.clock(v.since)}` : ''} by this Mac’s checks.`
          : `No base reward${v?.since ? ` since ${fmt.clock(v.since)}` : ''}. ${broken}`
      ).trim();
      break;
    case 'offline':
      tone = 'bad';
      headline = stateLine('Not earning', LINK_SHORT.provider_offline);
      summary = 'Nobody stopped it.';
      break;
    case 'paused':
      stoppedHeadline();
      break;
    case 'asleep':
      // A new install has no reading yet: that isn't sleep (S11).
      [headline, summary] = fresh
        ? [
            'Getting ready…',
            '',
          ]
        : [
            'This Mac was asleep.',
            v?.since
              ? `Asleep since ${fmt.clock(v.since)}.`
              : 'A sleeping Mac can’t earn.',
          ];
      break;
    case 'unknown': {
      const words: Record<string, [string, string]> = {
        no_account: [
          'Connect your Darkbloom account.',
          '',
        ],
        credits_stale: [
          stateLine('Not earning', DARKBLOOM_SIDE),
          'Earnings feed stale; can’t check now.',
        ],
        switching: [
          'Switching',
          '',
        ],
        darkbloom_updating: [
          stateLine('Stopped', 'update'),
          'Back in a few minutes.',
        ],
        autopilot_changing: [
          stateLine('Switching', 'Autopilot'),
          '',
        ],
        network_outage: [
          stateLine('Not earning', DARKBLOOM_SIDE),
          shared
            ? 'Darkbloom-side problem. Nothing to fix here.'
            : 'Nothing to fix here; waiting.',
        ],
        no_base_reward: [
          'Paid jobs only',
          'Macs under 24 GB get no base reward.',
        ],
        no_paid_jobs: [
          idleLine,
          `No paid job for ${quiet ?? 'a while'}.${ownChecks ? ` ${ownChecks}` : ''}`,
        ],
        waiting: [
          'Checking…',
          shared
            ? 'Too early to tell.'
            : 'Waiting for next check.',
        ],
      };
      [headline, summary] = (reason && words[reason]) || words.waiting;
      break;
    }
    default: {
      // No verdict: a 404 (this BloomGauge has no such check) or it can't be read now (S1).
      const absent = healthGap === 'absent';
      if (firstBroken) {
        tone = 'bad';
        // Without Darkbloom's verdict this is BloomGauge's reading, not a confirmed loss.
        headline = `Likely not earning · ${lowerFirst(firstBroken.value)}`;
      } else if (report) {
        headline = 'The local checks pass.';
      } else
        headline = absent
          ? 'Needs a newer BloomGauge.'
          : 'Can’t check right now.';
      summary = report
        ? absent
          ? 'Update BloomGauge to read earnings.'
          : 'Earnings unavailable right now.'
        : absent
          ? UPDATE_TO_CHECK
          : 'Can’t reach BloomGauge; retrying.';
    }
  }

  if (working) {
    tone = 'good';
    // The menu bar's words for a request in flight (native/menubar_glance.py, beta 56).
    headline = stateLine('Serving', 'request running');
    summary = '';
  }

  // Darkbloom 0.9.18 (#1344): no base reward below macOS 27, or without App Attest, as BK
  // Guardian's verdict.outside says (lib/macos27.ts). The Mac keeps serving and restarting
  // can't fix it, so it reads as the state with that reason, never as "Not earning".
  const notice = statusNotice(v?.baseOutside, { enabled: notices27 });
  if (
    notice &&
    !paused &&
    !updating &&
    (code === 'earning' ||
      working ||
      (code === 'not_eligible' &&
        !afterUpdate &&
        baseNoticeLink(notice.kind, v?.link ?? null)))
  ) {
    const paid = code === 'earning' || working;
    tone = 'warn';
    headline = stateLine(paid ? 'Serving' : 'Idle', notice.reason);
    summary = paid ? `${notice.summary} ${summary}`.trim() : notice.summary;
  }

  // The other AI app, named beside the verdict (B13).
  if (rival)
    summary = `${summary} ${rival.name ?? 'Another AI app'} also running (shares memory).`.trim();

  const budget = report?.bloomgauge?.budget ?? null;
  let bloomgauge = report?.bloomgauge?.detail ?? null;
  if (budget?.quarantine) {
    bloomgauge = budget.quarantine.reason ?? bloomgauge;
    act({
      label: 'Check Darkbloom on the Mac',
      detail: 'Restarts didn’t help. Ask in Darkbloom’s Slack.',
      screen: 'help#feedback',
    });
  } else if (budget?.retryAt && budget.retryAt > fmt.now && code !== 'earning')
    bloomgauge = `${bloomgauge ? bloomgauge + ' ' : ''}Next restart allowed at ${fmt.clock(budget.retryAt)}.`;

  // A link that already quotes BloomGauge's status line keeps it; it isn't repeated below.
  if (
    bloomgauge &&
    links.some((l) => l.did === bloomgauge || l.next === bloomgauge)
  )
    bloomgauge = null;
  // Raw model ids in BloomGauge's own sentences (its status line, its actions, Darkbloom's
  // detail) read as model names (Andrew, Oct 6: "Holding home model gemma-4-26b-qat-4bit…").
  // Python writes display names from beta 56 on; this covers older backends and the "Loading
  // <id>" lines it keeps on purpose.
  const ids = [
    ...knownModelIds(),
    v?.model,
    ...(p?.models ?? []),
    report?.bloomgauge?.trip?.model,
    report?.bloomgauge?.trip?.home,
    fit?.status.model,
    fit?.recommendation?.model,
    fit?.recommendation?.tryModel,
    serving?.model,
    ...(report?.actions ?? []).map((a) => a.model),
  ];
  const say = (s: string) => plain(labelIds(s, ids, fmt.model));
  const words = (s: string | null) => (s == null ? null : say(s));
  // A problem on Darkbloom's side after its update: nothing to do here but wait. A request in
  // flight: no restart or model change from here (it would cut the request off).
  const chosen =
    darkbloomSide || (working && (action as UserAction | null)?.run)
      ? null
      : (action as UserAction | null);
  return {
    tone,
    headline: say(headline),
    summary: say(summary),
    verdict: !!health,
    ...(reason === 'no_base_reward' && code === 'unknown' && !working
      ? { more: NO_BASE_MORE }
      : {}),
    links: links.map((l) => ({
      ...l,
      value: say(l.value),
      note: words(l.note),
      did: words(l.did),
      next: words(l.next),
      says: words(l.says),
      ...(l.more ? { more: say(l.more) } : {}),
      warnings: l.warnings.map((w) => ({
        ...w,
        title: say(w.title),
        text: say(w.text),
        fix: words(w.fix),
      })),
    })),
    action: chosen
      ? { ...chosen, label: say(chosen.label), detail: say(chosen.detail) }
      : null,
    bloomgauge: words(bloomgauge),
    quiet:
      !paused &&
      !working &&
      (code === 'base_only' ||
        (code === 'unknown' && reason === 'no_paid_jobs')),
    // BloomGauge logs some actions twice (a restore and its notice): shown once. The ladder's
    // internal 'stall-shadow' rows never.
    recent: (report?.actions ?? [])
      .filter((a) => a.kind !== 'stall-shadow')
      .filter(
        (a, i, all) =>
          !all
            .slice(0, i)
            .some((b) => b.detail === a.detail && Math.abs(b.at - a.at) <= 60),
      )
      .slice(0, 6)
      .map((a) => ({
        at: a.at,
        who: a.who,
        ok: a.ok,
        text: say(
          a.source === 'decision' && a.repeats > 1
            ? `${a.detail} (${a.repeats}×)`
            : a.detail,
        ),
      })),
  };
}

// ---- the Overview callout ----------------------------------------------------------------

export type Callout = {
  tone: 'warn' | 'bad' | 'neutral';
  title: string;
  detail: string;
};

/** One line on Overview while Darkbloom's verdict isn't "earning", else null. Deliberate quiet
 * never reads as an alarm: a stop is a neutral line; sleep, Darkbloom updating itself and
 * "can't tell yet" show nothing. */
export function overviewCallout(
  health: GuardianHealth | null,
  fmt: Fmt,
  serving: ServingNow | null = null,
  notices27 = BASE_REWARD_NOTICE_27,
): Callout | null {
  const v = health?.verdict;
  if (!v) return null;
  // Darkbloom 0.9.18: a quiet spell with no base reward because of macOS or App Attest (BK
  // Guardian's verdict.outside) is the state with its reason, not "Not earning". While paid
  // work comes, Overview's weekly card (components/dashboard/macos27.tsx) says it instead.
  const notice = statusNotice(v.baseOutside, { enabled: notices27 });
  if (
    notice &&
    v.code === 'not_eligible' &&
    baseNoticeLink(notice.kind, v.link ?? null)
  )
    return {
      tone: 'neutral',
      title: stateLine('Idle', notice.reason),
      detail: notice.summary,
    };
  // A request in flight: Overview's summary line says so ("working on a request for 18 min ·
  // paid when it finishes"); "Base reward only" under it would read as stuck (benb, Oct 2).
  if (serving && v.code === 'base_only') return null;
  const shared = !!health?.accountShared;
  // Within the model's normal quiet (long requests, b53): a calm line, never a warning
  // (Andrew, Oct 3 15:37: Qwen3.8's 15+ min requests tripped "Base reward only").
  if (normalQuiet(v)) {
    if (shared) return null;
    return {
      tone: 'neutral',
      title:
          v.minutes != null ? `${IDLE_WORD} ${durationText(v.minutes)}` : IDLE_WORD,
      detail: `Usual for ${v.model ? fmt.model(v.model) : 'this model'}.`,
    };
  }
  const since = v.since ? ` since ${fmt.clock(v.since)}` : '';
  switch (v.code) {
    case 'base_only':
      if (shared) return null; // never from another Mac's base reward (the verdict won't say it)
      return {
        tone: 'warn',
        // The glossary's state word: loaded, no paid jobs (Andrew, Oct 6).
        title:
          v.minutes != null ? `${IDLE_WORD} ${durationText(v.minutes)}` : IDLE_WORD,
        detail: `No paid jobs${since}${
          v.peers?.busy
            ? ', while Macs like yours get work.'
            : v.drought
              ? '; Macs like yours idle too.'
              : v.demand?.held
                ? `, while ${v.model ? fmt.model(v.model) : 'the model'} has demand.`
                : '.'
        }`,
      };
    case 'not_eligible':
      return {
        tone: 'bad',
        title: stateLine(
          'Not earning',
          LINK_SHORT[v.link ?? 'unknown'] ?? LINK_SHORT.unknown,
        ),
        // A shared account: the account got base rewards, so only this Mac's own checks count.
        detail: shared
          ? `Not ready${since}.`
          : `No base reward${since}.`,
      };
    case 'offline':
      return {
        tone: 'bad',
        title: stateLine('Not earning', LINK_SHORT.provider_offline),
        detail: `Nobody stopped it${since ? `; down${since}` : ''}.`,
      };
    case 'paused': {
      // A pause on purpose (native/guardian_pause.py) says who holds Darkbloom, in the verdict's
      // own sentence.
      const pauseBy = pausedBy(v);
      return {
        tone: 'neutral',
        // The glossary's state word for a deliberate stop (Andrew, Oct 6); a pause on purpose
        // is "Paused for power" (Oct 27).
        title: pauseBy
          ? pauseLine(pauseBy)
          : stateLine(
              'Stopped',
              mainReason(v) === 'user_stopped' ? 'by you' : null,
            ),
        detail: pauseBy
          ? v.detail
          : mainReason(v) === 'user_stopped'
            ? `You stopped Darkbloom${v.since ? ` at ${fmt.clock(v.since)}` : ''}.`
            : // G1's 'stopped' scope: a stop of yours, or an off-hour of Darkbloom's schedule.
              'Stopped on purpose.',
      };
    }
    default:
      return null;
  }
}

// ---- the Reliability card ----------------------------------------------------------------

export const CAUSES: Record<string, string> = {
  sleep: 'Asleep',
  bloomgauge: 'BloomGauge actions',
  'idle-unload': 'Idle unload',
  'darkbloom-update': 'Darkbloom update',
  network: 'Darkbloom network',
  user: 'Your stops and picks',
  unknown: 'Unknown',
};
export const WHO_LABELS: Record<Who, string> = {
  bloomgauge: 'BloomGauge',
  darkbloom: 'Darkbloom',
  you: 'You',
  mac: 'Mac restart',
  unknown: 'Unknown',
};

export type Card = {
  /** Anything to show at all. */
  available: boolean;
  ready24h: string;
  ready7d: string;
  /** Why the numbers are missing, when they are. */
  readyNote: string | null;
  /** What "ready" counts, in one short line (58 copy cut), the same on every account (pass 3:
   * defined once)... */
  readyLine: string;
  /** ...and in full, behind the card's ⓘ (on a shared account: this Mac's own checks, not
   * base rewards). */
  readyMeaning: string;
  /** Model loaded while online, this Mac against Macs like it, over the span the readings
   * cover: '24 h' or '7 d' once full, 'last 12 h' while a window fills, 'right now' for the
   * latest reading alone. Never the ready share. */
  peers: {
    window: string;
    self: string | null;
    peers: string;
    macs: number;
    cell: string;
  } | null;
  dark: { key: string; label: string; minutes: number; share: number }[];
  darkTotal: number;
  /** The week's not-ready time in one line, by cause ("Not ready 9 min in 7 days · Darkbloom
   * update"); null when there was none. Pass 3: a line, not a bar of the causes' mix, which
   * drew a 9-minute blip as a full week. */
  darkLine: string | null;
  restarts: {
    total: number;
    parts: { who: Who; label: string; count: number }[];
  } | null;
  recover: { minutes: number; runs: number } | null;
  /** The last problem: the stat ('Now', '4 h ago', 'Just now', 'None') and a few words more
   * ('since 7:12 AM', 'in 7 days'). */
  lastIncident: {
    ongoing: boolean;
    value: string;
    detail: string | null;
  } | null;
};

const median = (values: number[]) => {
  const s = [...values].sort((a, b) => a - b);
  if (!s.length) return null;
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
};

/** 'M5 Pro|48' → 'M5 Pro 48 GB'; 'M5 Pro|all' → 'M5 Pro, any memory'. */
export function cellName(cell: string): string {
  const at = cell.lastIndexOf('|');
  const memory = cell.slice(at + 1);
  if (at > 0 && memory === 'all') return `${cell.slice(0, at)}, any memory`;
  return at > 0 && /^\d+$/.test(memory)
    ? `${cell.slice(0, at)} ${memory} GB`
    : cell;
}

/** Incidents are dark runs while the Mac was awake that the user didn't cause. */
export function incidents(runs: DarkRun[], now: number) {
  const list = runs
    .filter((r) => !r.asleep && r.cause !== 'user' && now - r.end <= 7 * 86400)
    .sort((a, b) => b.end - a.end);
  const ended = list.filter((r) => !r.ongoing);
  const typical = median(ended.map((r) => r.minutes));
  const last = list[0] ?? null;
  return {
    recover: typical != null ? { minutes: typical, runs: ended.length } : null,
    last,
  };
}

/** The fewest hourly rows of readings a comparison needs (guardian_report.MIN_HOURS), and each
 * window's length in hours. */
export const PEER_MIN_HOURS = { '24h': 6, '7d': 48 } as const;
const WINDOW_HOURS = { '24h': 24, '7d': 168 } as const;
/** This Mac's own bar needs it online in at least this share of the window's readings, so it
 * is measured over about the same time as the Macs it is compared with. */
export const SELF_MIN_COVERAGE = 0.5;

/** A window's label: '24 h' or '7 d' once its readings cover it, 'last 12 h' until then, and
 * null below its minimum: never "7 d" on minutes of data (Review C S8, Review B S1). */
export function peerWindowLabel(
  name: '24h' | '7d',
  w: PeerWindow,
): string | null {
  const need = Math.max(w.minHours ?? 0, PEER_MIN_HOURS[name]);
  if (w.hours == null || w.hours < need) return null;
  const full = WINDOW_HOURS[name];
  const span = Math.min(Math.max(w.spanHours ?? w.hours, w.hours), full);
  return span >= full
    ? name === '7d'
      ? '7 d'
      : '24 h'
    : `last ${durationText(span * 60)}`;
}

/** What "ready" counts, once for every account (pass 3); how it is measured is readyMeaning. */
export const READY_LINE =
  'Ready = share of awake time this Mac could take paid work.';

export function reliabilityCard(
  health: GuardianHealth | null,
  report: GuardianReport | null,
  fmt: Fmt,
  /** Why `health` is null: a 404, or it can't be read right now (the default). */
  healthGap: Gap | null = null,
): Card {
  const week = health?.windows['7d'] ?? null;
  const shared = !!health?.accountShared;
  const causes = Object.keys(health?.causes7d ?? {}).length
    ? health!.causes7d
    : (week?.causes ?? {});
  const darkTotal = Object.values(causes).reduce((a, b) => a + b, 0);
  // Causes this version doesn't know count as unknown.
  const merged = new Map<string, number>();
  for (const [key, minutes] of Object.entries(causes))
    if (minutes > 0) {
      const known = key in CAUSES ? key : 'unknown';
      merged.set(known, (merged.get(known) ?? 0) + minutes);
    }
  const dark = [...merged]
    .sort((a, b) => b[1] - a[1])
    .map(([key, minutes]) => ({
      key,
      label: CAUSES[key],
      minutes,
      share: darkTotal ? minutes / darkTotal : 0,
    }));
  const r = report?.restarts?.['7d'] ?? null;
  const restarts = r
    ? {
        total: r.total,
        parts: WHO.map((who) => ({
          who,
          label: WHO_LABELS[who],
          count: r[who],
        })).filter((x) => x.count > 0),
      }
    : null;
  // Macs like this one: the longest window with enough readings, labelled by what it covers;
  // else the latest reading alone ("right now"); else nothing.
  let peers: Card['peers'] = null;
  const pw = report?.peers ?? null;
  for (const name of ['7d', '24h'] as const) {
    const w = pw?.windows[name];
    const label =
      w && w.peersWarm != null && w.peerMacs != null
        ? peerWindowLabel(name, w)
        : null;
    if (pw && w && label) {
      peers = {
        window: label,
        self:
          w.selfWarm != null && (w.selfCoverage ?? 1) >= SELF_MIN_COVERAGE
            ? percentText(w.selfWarm)
            : null,
        peers: percentText(w.peersWarm),
        macs: Math.round(w.peerMacs!),
        cell: cellName(pw.cell),
      };
      break;
    }
  }
  if (!peers && pw?.now && pw.now.online >= 5)
    peers = {
      window: 'right now',
      self: null,
      peers: percentText(pw.now.warm / pw.now.online),
      macs: pw.now.online,
      cell: cellName(pw.cell),
    };
  const { recover, last } = incidents(health?.darkRuns ?? [], fmt.now);
  // Not earning right now counts as a problem now, whatever the settled runs say.
  const v = health?.verdict;
  const since = (at: number | null | undefined) =>
    at != null ? `since ${fmt.clock(at)}` : null;
  const current =
    v &&
    ['base_only', 'not_eligible', 'offline'].includes(v.code) &&
    !normalQuiet(v)
      ? { ongoing: true, value: 'Now', detail: since(v.since) }
      : null;
  // Without base rewards to tell ready from dark (under 24 GB, one Mac on the account).
  const unmeasurable =
    health?.baseReward === false && health.eligibility !== 'local';
  // Day 1: Darkbloom has paid this account no base reward yet, so there is no ready share to
  // show (first-week report, change 6). Two dashes and "None in 7 days" alone read as a fault.
  const noRowsYet =
    !!health &&
    !unmeasurable &&
    !shared &&
    health.sli24h == null &&
    health.sli7d == null &&
    health.verdict.lastBaseAt == null;
  const ago = (at: number) => {
    const text = agoText(at, fmt.now); // 'just now' reads 'Just now' on its own (N1)
    return text.charAt(0).toUpperCase() + text.slice(1);
  };
  const lastIncident = health
    ? (current ??
      (last
        ? last.ongoing
          ? { ongoing: true, value: 'Now', detail: since(last.start) }
          : { ongoing: false, value: ago(last.end), detail: null }
        : unmeasurable
          ? null
          : {
              ongoing: false,
              value: 'None',
              detail: noRowsYet ? 'so far' : 'in 7 days',
            }))
    : null;
  const readyNote = !health
    ? healthGap === 'absent'
      ? 'Needs a newer BloomGauge.'
      : 'Earnings unavailable right now.'
    : unmeasurable
      ? 'No base reward, so readiness isn’t measured.'
      : noRowsYet
        ? 'No readings yet. Ready appears after Darkbloom’s first base reward.'
        : null;
  return {
    available: !!health || !!report,
    ready24h: percentText(health?.sli24h),
    ready7d: percentText(health?.sli7d),
    readyNote,
    readyLine: READY_LINE,
    readyMeaning: shared
      ? 'Other Macs on this account earn the base reward too, so ready here means BloomGauge’s own checks found this Mac loaded and verified, or it was paid for jobs, out of the time it was awake and not stopped by you.'
      : 'Ready means Darkbloom paid the base reward or jobs, out of the time this Mac was awake and not stopped by you.',
    peers,
    dark,
    darkTotal,
    darkLine: darkTotal
      ? `Not ready ${durationText(darkTotal)} in 7 days · ${dark
          .map((d) =>
            dark.length > 1 ? `${d.label} ${durationText(d.minutes)}` : d.label,
          )
          .join(', ')}`
      : null,
    restarts,
    recover,
    lastIncident,
  };
}

// ---- the feed: live, paused, or out of reach (Review C S1, T1) ------------------------------

export const FEED_SOURCES = ['health', 'report', 'updates', 'fit'] as const;
export type FeedSource = (typeof FEED_SOURCES)[number];
/** A reading older than this, on this device's clock, isn't the state now. */
export const STALE_SECONDS = 5 * 60;

/** Each source's last reply, and how its last request went. */
export type Feed = {
  health: GuardianHealth | null;
  report: GuardianReport | null;
  updates: GuardianUpdates | null;
  fit: GuardianFit | null;
  /** This device's clock when each source last answered (a reply or a 404). */
  receivedAt: Partial<Record<FeedSource, number>>;
  /** Sources whose last answer was a 404: not in this build. */
  absent: FeedSource[];
  /** Sources whose last request failed (no answer, or an error). */
  failed: FeedSource[];
  /** A poll has finished. */
  loaded: boolean;
};
export const emptyFeed = (): Feed => ({
  health: null,
  report: null,
  updates: null,
  fit: null,
  receivedAt: {},
  absent: [],
  failed: [],
  loaded: false,
});

/** One source's answer to a poll: its JSON (`missing`: a 404), or the error it failed with. */
export type FeedReply = { missing: boolean; value: unknown } | Error;

const READERS: { [S in FeedSource]: (value: unknown) => Feed[S] } = {
  health: readGuardianHealth,
  report: readGuardianReport,
  updates: readGuardianUpdates,
  fit: readGuardianFit,
};

/** A poll's answers folded into the feed: a reply replaces the source's value (null when it
 * doesn't read), a 404 clears it and marks it absent, an error keeps the last value and marks
 * the source failed. `at`: this device's clock. */
export function feedUpdate(
  feed: Feed,
  replies: Partial<Record<FeedSource, FeedReply>>,
  at: number,
): Feed {
  const next: Feed = {
    ...feed,
    receivedAt: { ...feed.receivedAt },
    absent: [...feed.absent],
    failed: [...feed.failed],
    loaded: true,
  };
  for (const source of FEED_SOURCES) {
    const reply = replies[source];
    if (reply === undefined) continue;
    if (reply instanceof Error) {
      if (!next.failed.includes(source)) next.failed.push(source);
      continue;
    }
    next.failed = next.failed.filter((s) => s !== source);
    next.absent = next.absent.filter((s) => s !== source);
    if (reply.missing) next.absent.push(source);
    (next as Record<FeedSource, unknown>)[source] = reply.missing
      ? null
      : READERS[source](reply.value);
    next.receivedAt[source] = at;
  }
  return next;
}

/** A poll that failed as a whole (it timed out): every source it asked for failed. */
export function feedFailed(feed: Feed, sources: readonly FeedSource[]): Feed {
  return {
    ...feed,
    loaded: true,
    failed: [...new Set([...feed.failed, ...sources])],
  };
}

/** The Mac's time at this device's `clock`: the newest reply's own `at`, moved on by the time
 * since it arrived (so a phone whose clock is off doesn't shift the Mac's timestamps). */
export function macClock(feed: Feed, clock: number): number {
  let best: { at: number; received: number } | null = null;
  for (const source of FEED_SOURCES) {
    const value = feed[source];
    const received = feed.receivedAt[source];
    if (value && received != null && (!best || received > best.received))
      best = { at: value.at, received };
  }
  return best ? best.at + (clock - best.received) : clock;
}

export type FeedState =
  | 'loading'
  | 'absent'
  | 'paused'
  | 'unreachable'
  | 'stale'
  | 'live';
export type FeedView = {
  state: FeedState;
  /** The Mac's time the views are drawn at (Fmt.now): now while live, frozen at the pause
   * while paused, the reading's own time while it isn't current. */
  now: number;
  /** The Mac's time of the pause, while the live view is paused. */
  pausedAt: number | null;
  /** The Mac's time of the reading shown, while it isn't current ("As of 7:12 AM"). */
  asOf: number | null;
  /** What the views are drawn from. */
  input: Required<Input>;
  /** Darkbloom's verdict or the report is there to draw from. */
  data: boolean;
  /** Some sources couldn't refresh; the rest are current. */
  partial: boolean;
};

/** What the Overview line, the card and the screen show (T1). `clock`: this device's clock;
 * `pausedAt`: this device's clock when the top-bar pause began (null while live). Paused, the
 * views freeze at the pause as the rest of the page does. When every request fails, BloomGauge
 * on the Mac can't be reached: the last reading stays, as of its time, never dropped for "this
 * version can't run the check". A 404 of both core sources is the only "not in this build". */
export function feedView(
  feed: Feed,
  clock: number,
  pausedAt: number | null,
  sources: readonly FeedSource[] = FEED_SOURCES,
): FeedView {
  const times = sources
    .filter((s) => feed[s] && feed.receivedAt[s] != null)
    .map((s) => feed.receivedAt[s]!);
  const newest = times.length ? Math.max(...times) : null;
  // One moment's view: the sources read within STALE_SECONDS before `ref`.
  const at = (ref: number | null): Required<Input> => {
    const pick = <S extends FeedSource>(s: S): Feed[S] | null => {
      const received = feed.receivedAt[s];
      return ref != null &&
        sources.includes(s) &&
        received != null &&
        received <= ref + 1 &&
        ref - received <= STALE_SECONDS
        ? feed[s]
        : null;
    };
    const health = pick('health');
    return {
      health,
      report: pick('report'),
      updates: pick('updates'),
      fit: pick('fit'),
      healthGap: health
        ? null
        : feed.absent.includes('health')
          ? 'absent'
          : 'unavailable',
      serving: null, // not a feed: the screen adds the snapshot's reading (GuardianWhy)
    };
  };
  const view = (
    state: FeedState,
    now: number,
    input: Required<Input>,
    extra: Partial<FeedView> = {},
  ): FeedView => ({
    state,
    now,
    pausedAt: null,
    asOf: null,
    input,
    data: !!(input.health || input.report),
    partial: false,
    ...extra,
  });
  if (feed.absent.includes('health') && feed.absent.includes('report'))
    return view('absent', macClock(feed, clock), at(null));
  if (pausedAt != null) {
    // A reading much older than the pause is shown as of its own time.
    const old = newest != null && pausedAt - newest > STALE_SECONDS;
    const pause = macClock(feed, pausedAt);
    const asOf = old ? macClock(feed, newest) : null;
    return view('paused', asOf ?? pause, at(old ? newest : pausedAt), {
      pausedAt: pause,
      asOf,
    });
  }
  if (!feed.loaded) return view('loading', macClock(feed, clock), at(null));
  if (sources.every((s) => feed.failed.includes(s))) {
    const asOf = newest != null ? macClock(feed, newest) : null;
    return view('unreachable', asOf ?? macClock(feed, clock), at(newest), {
      asOf,
    });
  }
  if (newest != null && clock - newest > STALE_SECONDS) {
    // Back on the screen after a while: the last reading until the next reply.
    const asOf = macClock(feed, newest);
    return view('stale', asOf, at(newest), { asOf });
  }
  return view('live', macClock(feed, clock), at(clock), {
    partial: sources.some((s) => feed.failed.includes(s)),
  });
}

/** The lines around the chain: why it isn't live (above it), as of when, and a part that
 * couldn't refresh (below it). */
export function feedNotice(
  view: FeedView,
  fmt: Fmt,
): { notice: string | null; asOf: string | null; footer: string | null } {
  const asOf = view.asOf != null ? `As of ${fmt.clock(view.asOf)}` : null;
  switch (view.state) {
    case 'loading':
      return { notice: null, asOf: null, footer: null };
    case 'absent':
      return {
        notice: UPDATE_TO_CHECK,
        asOf: null,
        footer: null,
      };
    case 'paused':
      return {
        notice: `Paused at ${fmt.clock(view.pausedAt ?? view.now)}`,
        asOf,
        footer: null,
      };
    case 'unreachable':
      return {
        notice: 'Can’t reach this Mac.',
        asOf,
        footer: null,
      };
    case 'stale':
      return { notice: null, asOf, footer: null };
    default:
      return {
        notice: null,
        asOf: null,
        footer: view.partial
          ? 'Last reading shown.'
          : null,
      };
  }
}

// ---- "Try it": the model controls' manual switch, from here (Review C B2, T1) ---------------

export type TryStep =
  | { step: 'blocked'; text: string }
  | { step: 'confirm'; text: string; button: string; request: ManualRequest };

/** The confirmation says what the pick changes, in the model controls' own words: with the
 * Manager on (their `mode` 'demand'; `manager`, the report's reading, null when unknown) the
 * pick becomes the model it holds, a lasting change (manager.manual_queued); otherwise
 * automatic switching stays off. */
export function tryConfirmation(
  state: ManualControl,
  name: string,
  manager: boolean | null = null,
): string {
  const managed = state.mode === 'demand' && manager !== false;
  const effect = manualPickEffect(name, managed);
  if (state.providerControl.status === 'stopped')
    return `Start ${name}? ${manualConsequence({
      label: name,
      current: '',
      fit: '',
      stopped: true,
      sameRunning: false,
      setup: false,
      managed,
    })} ${effect}`;
  return `Switch to ${name}? Darkbloom restarts (the base reward skips about one payment). ${effect}`;
}

/** A Qwen model's SSD-writes note after the confirmation. */
const writes = (model: string) => {
  const note = writesNote([model]);
  return note ? ` ${note}` : '';
};

/** "Try it" once the model controls' status is in (`state`, GET /api/model-control): their
 * own blocker, or that the status can't be read; else the confirmation and the request the
 * model controls would send. `now`: this device's clock; `name`: the model's short name. */
export function tryStep(
  state: unknown,
  model: string,
  name: string,
  requestId: string,
  now: number,
  manager: boolean | null = null,
  /** "Try X for 1 h": a trial (the model controls' own, manualRequest's trialHours) when
   * Darkbloom runs another model; else the plain switch or start. `back`: the model running
   * now, by name (where the trial goes back). */
  trial?: { hours: TrialHours; back: string },
): TryStep {
  if (!validManualControl(state))
    return { step: 'blocked', text: 'Model status isn’t available right now.' };
  const blocker = manualBlocker(state, model, now);
  if (blocker) return { step: 'blocked', text: blocker };
  if (
    trial &&
    state.providerControl.status !== 'stopped' &&
    model !== state.currentModel
  ) {
    const managed = state.mode === 'demand' && manager !== false;
    const length = trial.hours ? ` for ${trialLabel(trial.hours)}` : '';
    return {
      step: 'confirm',
      text: `Try ${name}${length}? Darkbloom restarts (the base reward skips about one payment). ${trialText(name, trial.back, trial.hours, now, managed).replace(/^Try: /, '')}${writes(model)}`,
      button: `Try for ${trialLabel(trial.hours)}`,
      request: manualRequest(state, model, requestId, trial.hours),
    };
  }
  return {
    step: 'confirm',
    text: tryConfirmation(state, name, manager) + writes(model),
    button:
      state.providerControl.status === 'stopped' ? 'Start now' : 'Switch now',
    request: manualRequest(state, model, requestId),
  };
}
