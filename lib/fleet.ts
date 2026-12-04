// My Macs: per-model rollup across a fleet (native/machines.py `models`) and, for a fleet too big
// for cards (more than CARDS Macs), the table's summary counts and pages of rows.
import { IDLE_WORD, timesUsual } from './glossary';

export type FleetDemand = {
  load: number;
  warm: number;
  pressure: number;
  typicalPressure: number | null;
  ratio: number | null;
};
export type FleetModel = {
  model: string;
  macs: string[];
  /** How many Macs serve it (the summary view; `macs` is empty once the page is a table). */
  count?: number;
  ratePerHour: number | null;
  demand: FleetDemand | null;
};

const finite = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);

export function validFleetModels(v: unknown): v is FleetModel[] {
  return (
    Array.isArray(v) &&
    v.length <= 40 &&
    v.every(
      (m) =>
        !!m &&
        typeof m === 'object' &&
        typeof m.model === 'string' &&
        Array.isArray(m.macs) &&
        m.macs.every((id: unknown) => typeof id === 'string') &&
        (m.ratePerHour === null || finite(m.ratePerHour)) &&
        (m.demand === null ||
          (!!m.demand &&
            finite(m.demand.load) &&
            finite(m.demand.warm) &&
            finite(m.demand.pressure) &&
            (m.demand.ratio === null || finite(m.demand.ratio)))),
    )
  );
}

/** Below this share of usual, load draws in the low tone (the Pulse hint's "low" too). */
export const QUIET_DEMAND = 0.5;

/** A model's load against its usual for this time of day, as the glossary writes it
 * ("2.1× usual", always a number; native/demand_alerts.py `usual_levels`). The tone only
 * colours it. */
export function demandLabel(d: FleetDemand | null): {
  text: string;
  tone: 'high' | 'normal' | 'low' | 'unknown';
} {
  if (!d) return { text: 'No load reading', tone: 'unknown' };
  if (d.ratio === null)
    return {
      text: `${d.load} requests · ${d.warm} warm Macs`,
      tone: 'unknown',
    };
  const text = timesUsual(d.ratio);
  if (d.ratio >= 1.5) return { text, tone: 'high' };
  if (d.ratio < QUIET_DEMAND) return { text, tone: 'low' };
  return { text, tone: 'normal' };
}

/** Up to this many Macs the page draws a card each; above it, a table (native/machines.py CARDS). */
export const CARDS = 12;
/** Rows a table page asks for (native/machines.py PAGE). */
export const PAGE = 25;

export const GROUPS = [
  'serving',
  'idle',
  'starting',
  'stopped',
  'attention',
] as const;
export type FleetGroup = (typeof GROUPS)[number];
export type FleetCounts = Record<FleetGroup, number>;

/** The strip's words (the glossary's: Idle reads "Waiting for paid jobs" everywhere). */
export const GROUP_LABEL: Record<FleetGroup, string> = {
  serving: 'Serving',
  idle: IDLE_WORD,
  starting: 'Starting',
  stopped: 'Stopped',
  attention: 'Needs attention',
};

/** A row's status when it has no Mac state word yet (or any more). */
export const STATUS_WORDS: Record<string, string> = {
  connected: 'Connected',
  connecting: 'Connecting',
  stale: 'Offline',
  unreachable: "Can't reach",
  'identity-changed': 'Mac identity changed',
  'duplicate-device': 'Duplicate device',
};

export type FleetRow = {
  installation: string;
  name: string;
  local: boolean;
  url: string | null;
  status: string;
  /** lib/glossary MAC_STATES word (macState), or null: connecting, a changed identity, a duplicate. */
  state: string | null;
  group: FleetGroup;
  reason: string | null;
  /** Who holds its Darkbloom on purpose (native/machines.py PAUSES) while it is Stopped; a Mac
   * on an older BloomGauge sends none. */
  pause?: string | null;
  /** "M1 Max · 64 GB". */
  class: string;
  models: string[];
  modelCount: number;
  ratePerHour: number | null;
  rateWindowSeconds: number | null;
  knownInferenceUsd: number | null;
  included: boolean;
  at: number | null;
  optimizer: string | null;
  strategy: string | null;
};
export type RowsPage = {
  at: number;
  hours: number;
  canManage: boolean;
  total: number;
  matched: number;
  offset: number;
  limit: number;
  sort: string;
  rows: FleetRow[];
  names?: Record<string, unknown>;
};

export const SORTS = [
  'attention',
  'name',
  'state',
  'now',
  'pay',
  'chip',
] as const;
export type FleetSort = (typeof SORTS)[number];
export type RowsQuery = {
  sort: FleetSort;
  /** Unset: the sort's own direction (pace and pay largest first, the rest A to Z). */
  dir?: 'asc' | 'desc';
  state: FleetGroup | '';
  q: string;
  chip: string;
  model: string;
  offset: number;
};
export const NO_QUERY: RowsQuery = {
  sort: 'attention',
  state: '',
  q: '',
  chip: '',
  model: '',
  offset: 0,
};

export const defaultDir = (sort: FleetSort): 'asc' | 'desc' =>
  sort === 'now' || sort === 'pay' ? 'desc' : 'asc';

/** The query a header click makes: the same column flips its direction, a new one starts in its
 * own; either way the table goes back to its first page. */
export function sortedBy(query: RowsQuery, sort: FleetSort): RowsQuery {
  const dir = query.dir ?? defaultDir(query.sort);
  return {
    ...query,
    sort,
    dir:
      sort === query.sort ? (dir === 'asc' ? 'desc' : 'asc') : defaultDir(sort),
    offset: 0,
  };
}

/** GET /api/machines/rows?… for this range and query (only what is set). */
export function rowsPath(hours: number, query: RowsQuery): string {
  const p = new URLSearchParams({
    hours: String(hours),
    sort: query.sort,
    limit: String(PAGE),
  });
  if (query.dir) p.set('dir', query.dir);
  if (query.offset) p.set('offset', String(query.offset));
  if (query.state) p.set('state', query.state);
  const q = query.q.trim().slice(0, 160);
  if (q) p.set('q', q);
  if (query.chip) p.set('chip', query.chip);
  if (query.model) p.set('model', query.model);
  return `/api/machines/rows?${p}`;
}

/** Whether any filter narrows the table. */
export const filtered = (query: RowsQuery): boolean =>
  !!(query.state || query.q.trim() || query.chip || query.model);

/** "1–25 of 500", "0 of 0". */
export function pageText(offset: number, shown: number, matched: number) {
  return shown
    ? `${offset + 1}–${offset + shown} of ${matched}`
    : `0 of ${matched}`;
}

export function validCounts(v: unknown): v is FleetCounts {
  const c = v as Record<string, unknown> | null;
  return (
    !!c &&
    typeof c === 'object' &&
    GROUPS.every((g) => Number.isInteger(c[g]) && (c[g] as number) >= 0)
  );
}

const optionalNumber = (n: unknown) => n === null || finite(n);

/** `peerOrigin` is lib/phone-access isPeerOrigin: another Mac's row links to its address. */
export function validRows(
  v: unknown,
  hours: number,
  peerOrigin: (url: unknown) => boolean,
): v is RowsPage {
  const d = v as RowsPage;
  return (
    !!d &&
    d.hours === hours &&
    Number.isInteger(d.total) &&
    Number.isInteger(d.matched) &&
    Number.isInteger(d.offset) &&
    d.matched <= d.total &&
    Array.isArray(d.rows) &&
    d.rows.length <= 100 &&
    d.rows.every(
      (r) =>
        !!r &&
        typeof r.name === 'string' &&
        /^[a-f0-9]{32}$/.test(r.installation) &&
        r.status in STATUS_WORDS &&
        typeof r.local === 'boolean' &&
        (r.local || peerOrigin(r.url)) &&
        (GROUPS as readonly string[]).includes(r.group) &&
        (r.state === null || typeof r.state === 'string') &&
        typeof r.class === 'string' &&
        Array.isArray(r.models) &&
        r.models.every((m) => typeof m === 'string') &&
        optionalNumber(r.ratePerHour) &&
        optionalNumber(r.knownInferenceUsd) &&
        optionalNumber(r.at),
    )
  );
}
