/**
 * Compare by load (Analysis, 1.61 F2 and F3; Andrew, Oct 14): one table, loads down the side,
 * up to four models across, each cell dollars per warm hour at that load. The rules here are
 * the approved mock's (scope-1.61 section 7), checked against its real public numbers:
 *
 *   Macs like yours  the hosted file's class rows, `LiveZones` (`classZones` of GET
 *                    /api/optimizer?view=zones): per model eight load bins of [ten-minute
 *                    readings, mean $/h at list price per Mac]. A model with no row of its own
 *                    class takes the same chip's any-memory row (`LiveZones.chip`), starred,
 *                    always gray, never best. One source per model, never bins of both, and a
 *                    'legacy' row (the site's older count) is never used, as the Model demand
 *                    tile does.
 *   Your Mac         this Mac's own measured bands (native/demand_baselines.compare, GET
 *                    /api/optimizer/baselines?view=compare): [half-hours, $ per warm hour].
 *                    Paid credits, not list-price estimates: the screen says so.
 *
 * A cell is firm (a number, can win its row), rough (a number in gray: few readings, or
 * borrowed), few (some readings, too few to show: a dash) or none (a dash). Green is the best
 * firm number in a row (one per row), but only when the row has two firm numbers to compare. A missing number is never 0, NaN or undefined.
 *
 * No React and no recharts in here, so it runs under `node --test`.
 */
import { PAY_ZONE_BIN_EDGES } from './pay-zone-table';
import { centsText } from './model-pay';
import { distinctLabels } from './model-label';
import {
  BAR_MAX,
  MIN_OWN_PERIODS,
  barPosition,
  pressureText,
} from './pay-zones';
import type { LiveBins, LiveZones } from './pay-zones';
import type { NetworkViewModel } from './macs-like-yours';
import { expectedWords, rangeText } from './expected-pay';
import type { Expected } from './expected-pay';

/**
 * The table's thresholds. PLACEHOLDERS until Andrew's Mac check (C1) shows how noisy a load
 * band is: change them here and nowhere else.
 */
export const RULES = {
  /** A public number shows from this many readings (ten-minute windows: 2 hours), the Model
   * demand tile's rule (pay-zones MIN_BIN_WINDOWS). */
  showReadings: 12,
  /** ...and can win a row from this many (5 hours). */
  winReadings: 30,
  /** Your Mac: a number shows from this many half-hours (2 hours)... */
  showHalfHours: 4,
  /** ...and can win a row from this many (5 hours). */
  winHalfHours: 10,
  /** Firm numbers within this share of the row's top also count as best. 0: one green box per
   * row, the top model only (Andrew, Oct 20: two green boxes in one load, 5.1¢ and 6.1¢, "makes
   * no sense"). The 1.62 build had 25%. */
  tie: 0,
  /** A row needs this many firm numbers before any is named best. */
  minFirm: 2,
  /** "Usual load" needs this many hours of the week's readings. */
  usualMinHours: 24,
} as const;

/** "Right now" is a live reading for this long, a reading from the hosted file (built hourly)
 * for longer; a phone's clock can differ from the Mac's by a few seconds. */
export const LIVE_NOW_SECONDS = 300;
export const FILE_NOW_SECONDS = 3 * 3600;
const CLOCK_SLACK_SECONDS = 60;

/** The most models the table shows (the chart dashes the fourth). */
export const MAX_COLUMNS = 4;
/** Your Mac looks back this many days. */
export const OWN_DAYS = 30;
/** Darkbloom's spam fix (Oct 25 2026, 20:00 UTC; native/expected_pay.py EPOCH) changed what a
 * request pays, so Your Mac's bands start there: older pay never sets a band. */
export const PAY_EPOCH = 1792958400;
/** Where Your Mac's numbers start: the range's start, never before PAY_EPOCH. */
export const ownStart = (start: number) => Math.max(start, PAY_EPOCH);
/** Your Mac's look-back: days, null for all history, or 'fix' when it starts at PAY_EPOCH. */
export type OwnSpan = number | null | 'fix';
/** The span a report covers: 'fix' when it was cut at PAY_EPOCH, else its days. */
export const ownSpan = (
  report: OwnReport | null | undefined,
  all = false,
): OwnSpan =>
  report && report.from <= PAY_EPOCH ? 'fix' : all ? null : ownDays(report);
const spanText = (days: OwnSpan) =>
  days === 'fix'
    ? 'since Darkbloom’s Oct 25 spam fix'
    : days === null
      ? 'all history'
      : `last ${days} days`;

/** The load bins of the Model demand bar: bin i runs from EDGES[i] to the next edge, the last
 * is open. */
export const EDGES: readonly number[] = PAY_ZONE_BIN_EDGES;
export const BIN_COUNT = EDGES.length;
/** The table's rows: every bin but the first, "under 0.1", where every model earns about $0. */
export const ROW_BINS: readonly number[] = Array.from(
  { length: BIN_COUNT - 1 },
  (_, i) => i + 1,
);

/** What the rows are measured in. Request load (requests per Mac serving the model) is the
 * Model demand bar's; demand per Mac (Andrew's pick, Oct 27) is each model-hour's input and
 * output tokens at list price over the Macs serving it, in $ per Mac-hour
 * (native/demand_baselines.py WORTH_EDGES): it counts request size, which load does not. */
export type Axis = {
  kind: 'load' | 'worth';
  /** Bin i runs from edges[i] to the next edge; the last is open. */
  edges: readonly number[];
  /** Where the chart's scale ends. */
  max: number;
  /** "0.25", "1.5¢". */
  text: (x: number) => string;
  /** 0 to 1 along the chart (log scale), and back. */
  position: (x: number) => number;
  at: (position: number) => number;
  ticks: readonly number[];
};
const logScale = (first: number, max: number) => ({
  position: (x: number) =>
    Math.min(
      1,
      Math.max(0, Math.log1p(Math.max(0, x) / first) / Math.log1p(max / first)),
    ),
  at: (pos: number) =>
    first * Math.expm1(Math.min(1, Math.max(0, pos)) * Math.log1p(max / first)),
});
export const LOAD_AXIS: Axis = {
  kind: 'load',
  edges: PAY_ZONE_BIN_EDGES,
  max: BAR_MAX,
  text: (x) => pressureText(x),
  position: barPosition,
  at: (pos) =>
    0.1 * Math.expm1(Math.min(1, Math.max(0, pos)) * Math.log1p(BAR_MAX / 0.1)),
  ticks: [0, 0.1, 0.25, 0.5, 1, 2, BAR_MAX],
};
export const WORTH_EDGES: readonly number[] = [
  0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16,
];
const WORTH_MAX = 0.32;
/** Demand per Mac in cents, as short as it reads: "0.25¢", "0.9¢", "1.4¢", "2¢", "16¢". */
const worthText = (usd: number) => {
  const c = usd * 100;
  const n =
    c >= 10
      ? Math.round(c)
      : c < 0.5
        ? Number(c.toFixed(2))
        : Number(c.toFixed(1));
  return `${n}¢`;
};
export const WORTH_AXIS: Axis = {
  kind: 'worth',
  edges: WORTH_EDGES,
  max: WORTH_MAX,
  text: worthText,
  ...logScale(WORTH_EDGES[1], WORTH_MAX),
  ticks: [0, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, WORTH_MAX],
};

export type Basis = 'pool' | 'own';
export const needs = (basis: Basis) =>
  basis === 'own'
    ? { show: RULES.showHalfHours, win: RULES.winHalfHours }
    : { show: RULES.showReadings, win: RULES.winReadings };

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

// -- Loads and money --------------------------------------------------------------------------

/** The bin a load (or demand per Mac, on that axis) falls in. */
export function binOf(load: number, axis: Axis = LOAD_AXIS): number {
  let bin = 0;
  for (let i = 0; i < axis.edges.length; i++)
    if (load >= axis.edges[i]) bin = i;
  return bin;
}

export const loadText = (load: number) => pressureText(load);

/** "0.25 to 0.5", "2 or more"; the first bin is "under 0.1". On demand per Mac: "1 to 2¢". */
export function bandName(bin: number, axis: Axis = LOAD_AXIS): string {
  const { edges } = axis;
  const n = edges.length;
  // One ¢ at the end of a range: "1 to 2¢".
  const bare = (x: number) => axis.text(x).replace('¢', '');
  if (bin <= 0) return `under ${axis.text(edges[1])}`;
  if (bin >= n - 1) return `${axis.text(edges[n - 1])} or more`;
  return `${bare(edges[bin])} to ${axis.text(edges[bin + 1])}`;
}

/** "load 0.25 to 0.5" or "demand 1 to 2¢"; `now`: "load 0.65", "demand 1.4¢". */
export const rowWords = (axis: Axis, bin: number) =>
  `${axis.kind === 'worth' ? 'demand' : 'load'} ${bandName(bin, axis)}`;
export const levelWords = (axis: Axis, x: number) =>
  `${axis.kind === 'worth' ? 'demand' : 'load'} ${axis.text(x)}`;

/** Dollars per warm hour in cents, as everywhere on Analysis (1.63): "7.2¢", from 10¢ whole. */
export const payText = (usd: number) => centsText(usd * 100);

/** The hours behind a number, short, for under a gray one: Your Mac counts half-hours, Macs
 * like yours ten-minute readings ("2 h", "3.5 h"; under an hour, "<1 h"). */
export function hoursShort(count: number, basis: Basis): string {
  const hours = basis === 'own' ? count / 2 : count / 6;
  if (hours < 1) return '<1 h';
  return `${hours < 10 ? Math.round(hours * 2) / 2 : Math.round(hours)} h`;
}

/** Half-hours as the time they are: 1 -> "30 minutes", 2 -> "1 hour", 5 -> "2.5 hours". */
export const hoursText = (halfHours: number) => {
  if (halfHours === 1) return '30 minutes';
  const hours = halfHours / 2;
  return hours === 1 ? '1 hour' : `${hours} hours`;
};

// -- Where the numbers come from ---------------------------------------------------------------

/** One model's eight bins from one source. `borrowed`: the same chip's any-memory row. */
export type ModelRows = {
  bins: LiveBins;
  borrowed: boolean;
  /** Bins whose number pays less than one at a lower load (drops). */
  drops?: readonly boolean[];
  /** Your Mac: $ per warm hour per unit of the row's level, over all its measured half-hours
   * (demand_baselines.per_level). Fills thin rows (fillOf). */
  perLevel?: number;
};
export type RowSource = Map<string, ModelRows>;

/** Macs like yours shows cents only from bins priced by each model's own tokens (Oct 27: the
 * older network-prompt pricing underprices input-heavy models such as Qwen 9B). */
export const tokenPriced = (zones: LiveZones | null | undefined) =>
  !!zones?.tokens;

/** Macs like yours by demand per Mac: each model's own-class row, else the same chip's any-memory
 * row (classZones `tokens`). */
export function tokenRows(
  zones: LiveZones | null | undefined,
  cell: string | null | undefined,
): RowSource {
  const out: RowSource = new Map();
  const tokens = zones?.tokens;
  if (!tokens) return out;
  for (const [id, bins] of Object.entries((cell && tokens.classes[cell]) || {}))
    out.set(id, { bins, borrowed: false });
  for (const [id, bins] of Object.entries(tokens.chip ?? {}))
    if (!out.has(id)) out.set(id, { bins, borrowed: true });
  return out;
}

/** Macs like yours: each model's own-class row, else the same chip's any-memory row. */
export function publicRows(
  zones: LiveZones | null | undefined,
  cell: string | null | undefined,
): RowSource {
  const out: RowSource = new Map();
  if (!zones) return out;
  const own = cell ? zones.classes[cell] : undefined;
  for (const [id, bins] of Object.entries(own?.models ?? {}))
    if (own?.methods?.[id] !== 'legacy') out.set(id, { bins, borrowed: false });
  for (const [id, bins] of Object.entries(zones.chip?.models ?? {}))
    if (!out.has(id) && zones.chip?.methods?.[id] !== 'legacy')
      out.set(id, { bins, borrowed: true });
  return out;
}

/** The chip's name in "All M5 Pro Macs, any memory size" ('M5 Pro|all' -> 'M5 Pro'). */
export const chipName = (zones: LiveZones | null | undefined) =>
  zones?.chip?.cell.split('|')[0] || null;

/** What GET /api/optimizer/baselines?view=compare sends (demand_baselines.compare). */
export type OwnReport = {
  at: number;
  from: number;
  to: number;
  /** model id -> eight bins of [half-hours measured, $ per warm hour or null]. */
  models: Record<string, LiveBins>;
  /** model id -> $ per warm hour per unit of load (ModelRows.perLevel). */
  perLevel?: Record<string, number>;
  /** The same half-hours by demand per Mac (WORTH_EDGES), with each model's level now and usual
   * level; absent when the Mac has no prices or network file yet. */
  worth?: {
    models: Record<string, LiveBins>;
    perLevel?: Record<string, number>;
    now: Record<string, { usd: number; at: number }>;
    usual: Record<string, Usual>;
  };
};

/** The compare report read defensively: null unless it is ours (the same eight bins); a
 * malformed model is left out and a malformed bin is empty. */
export function readOwnReport(value: unknown): OwnReport | null {
  if (!record(value)) return null;
  const { at, from, to, edges, models } = value;
  if (!finite(at) || !finite(from) || !finite(to) || to <= from) return null;
  if (
    !Array.isArray(edges) ||
    edges.length !== EDGES.length ||
    !edges.every((e, i) => finite(e) && Math.abs(e - EDGES[i]) < 1e-9) ||
    !record(models)
  )
    return null;
  const out: Record<string, LiveBins> = {};
  const perLevel: Record<string, number> = {};
  for (const [id, raw] of Object.entries(models)) {
    const bins = readBins(raw, BIN_COUNT);
    if (!bins) continue;
    out[id] = bins;
    const rate = readRate(raw);
    if (rate !== null) perLevel[id] = rate;
  }
  const worth = readWorth(value.worth);
  return { at, from, to, models: out, perLevel, ...(worth ? { worth } : {}) };
}

const readRate = (raw: unknown): number | null =>
  record(raw) && finite(raw.perLevel) && raw.perLevel >= 0 ? raw.perLevel : null;

function readBins(raw: unknown, count: number): LiveBins | null {
  const bins = record(raw) ? raw.bins : null;
  if (!Array.isArray(bins) || bins.length !== count) return null;
  return bins.map((b): [number, number | null] =>
    Array.isArray(b) && finite(b[0]) && b[0] >= 0
      ? [b[0], finite(b[1]) && b[1] >= 0 ? b[1] : null]
      : [0, null],
  );
}

/** The report's demand-per-Mac side, or null unless it has the same eight bins. */
function readWorth(value: unknown): OwnReport['worth'] | null {
  if (!record(value) || !record(value.models)) return null;
  const { edges } = value;
  if (
    !Array.isArray(edges) ||
    edges.length !== WORTH_EDGES.length ||
    !edges.every((e, i) => finite(e) && Math.abs(e - WORTH_EDGES[i]) < 1e-9)
  )
    return null;
  const out: NonNullable<OwnReport['worth']> = {
    models: {},
    perLevel: {},
    now: {},
    usual: {},
  };
  for (const [id, raw] of Object.entries(value.models)) {
    const bins = readBins(raw, WORTH_EDGES.length);
    if (!bins || !record(raw)) continue;
    out.models[id] = bins;
    const rate = readRate(raw);
    if (rate !== null) out.perLevel![id] = rate;
    const now = raw.now;
    if (record(now) && finite(now.usd) && now.usd >= 0 && finite(now.at))
      out.now[id] = { usd: now.usd, at: now.at };
    const u = raw.usual;
    if (
      record(u) &&
      finite(u.lo) &&
      finite(u.hi) &&
      finite(u.hours) &&
      u.lo >= 0 &&
      u.hi >= u.lo
    )
      out.usual[id] = { lo: u.lo, hi: u.hi, hours: u.hours };
  }
  return out;
}

/** Your Mac's rows: by demand per Mac when the report has it, else by request load. */
export function ownRows(report: OwnReport | null | undefined): RowSource {
  const out: RowSource = new Map();
  const side = report?.worth ?? report;
  for (const [id, bins] of Object.entries(side?.models ?? {})) {
    const perLevel = side?.perLevel?.[id];
    out.set(id, {
      bins,
      borrowed: false,
      ...(perLevel !== undefined ? { perLevel } : {}),
    });
  }
  return out;
}

/** The axis Your Mac's rows are on (ownRows). */
export const ownAxis = (report: OwnReport | null | undefined): Axis =>
  report?.worth ? WORTH_AXIS : LOAD_AXIS;

/** Demand per Mac now is the network file's newest complete hour, which publishes 2-3 hours
 * late: it says now for 4 hours (native/expected_pay.py FEED_AGE). */
export const WORTH_NOW_SECONDS = 4 * 3600 + 3600;

/** Right now's and the usual level of each model on Your Mac's demand-per-Mac rows. */
export function ownLevels(
  report: OwnReport | null | undefined,
  now: number,
): Levels | undefined {
  const w = report?.worth;
  if (!w) return undefined;
  return {
    now: (id) => {
      const n = w.now[id];
      return n && now - n.at < WORTH_NOW_SECONDS ? n.usd : null;
    },
    usual: (id) => w.usual[id] ?? null,
  };
}

/** How many days Your Mac's numbers cover. */
export const ownDays = (report: OwnReport | null | undefined) =>
  report
    ? Math.max(1, Math.round((report.to - report.from) / 86400))
    : OWN_DAYS;

// -- Cells -------------------------------------------------------------------------------------

export type CellKind = 'firm' | 'rough' | 'few' | 'none';
export type Cell = {
  kind: CellKind;
  /** The number, for firm and rough cells. */
  usd: number | null;
  /** Readings (Macs like yours) or half-hours (Your Mac) behind the bin. */
  count: number;
  /** The number is the same chip's any-memory figure. */
  borrowed: boolean;
  /** The source has no row for this model at all. */
  absent: boolean;
  /** The number pays less than one at a lower load (drops). */
  drop?: boolean;
  /** Your Mac: no measured number here; the number is the model's pay per unit of level x this
   * row's level (fillOf). Always rough. */
  filled?: boolean;
};
/** A cell that shows a number (firm or rough). */
export type NumberCell = Cell & { kind: 'firm' | 'rough'; usd: number };
export const shown = (cell: Cell | null | undefined): cell is NumberCell =>
  !!cell &&
  (cell.kind === 'firm' || cell.kind === 'rough') &&
  cell.usd !== null;

/** A model's bins with each shown number that pays less than a shown one at a lower load marked.
 * Andrew (Oct 27): "there should be no scenario where a higher load = worse pay". It holds for
 * most models, but load counts requests, not their size: on Qwen 3.5 9B the busier hours were
 * floods of small requests (this Mac, Oct 13-27: about 590 output tokens each against about 8,400
 * in quiet hours), and Macs like yours show the same fall over 69 to 162 readings a band. So the
 * number stays what was measured and a tapped cell says why it is lower (his pick, Oct 27). */
export function drops(
  rows: ModelRows | undefined,
  basis: Basis,
): ModelRows | undefined {
  if (!rows) return rows;
  const { show } = needs(basis);
  let top = -Infinity;
  const marks = rows.bins.map(([count, usd]) => {
    if (count < show || usd === null || !finite(usd) || usd < 0) return false;
    const drop = usd < top;
    top = Math.max(top, usd);
    return drop;
  });
  return marks.some(Boolean) ? { ...rows, drops: marks } : rows;
}

/** A row's level for a filled number: the middle of its band on a log scale (the first band,
 * from 0, its upper half; the open last band 1.4 x its edge), as the backtest used. */
export function rowLevel(axis: Axis, bin: number): number {
  const lo = axis.edges[bin];
  const hi = axis.edges[bin + 1];
  if (hi === undefined) return lo * 1.4;
  return lo > 0 ? Math.sqrt(lo * hi) : hi / 2;
}

/** Your Mac's number for a row it has too few half-hours in: the model's pay per unit of level
 * x the row's level. Only one row past the rows it has run at (two or more out missed by 4.7x
 * in the backtest), and above them never more than its best measured row (pay flattens at the
 * Mac's ceiling). Nov 2 backtest on the Macs that share activity (each hour told only from
 * earlier ones): by load, ~11,000 Mac-hours, these missed actual pay by 2.00x where a plain
 * average ignoring load missed by 2.50x and measured rows by 2.18x; by demand, the last 24 h,
 * 1.44x vs 1.75x and 1.37x. Filled vs plain: 0.71-0.93 (90% CI, bootstrap by Mac and by 3-hour
 * block). Null when it does not apply. */
export function fillOf(
  rows: ModelRows | undefined,
  bin: number,
  axis: Axis,
): number | null {
  if (!rows || rows.borrowed || rows.perLevel === undefined) return null;
  const { show } = needs('own');
  const seen = rows.bins.flatMap(([n], i) => (n > 0 ? [i] : []));
  if (!seen.length) return null;
  const first = seen[0];
  const last = seen[seen.length - 1];
  if (bin < first - 1 || bin > last + 1) return null;
  let usd = rows.perLevel * rowLevel(axis, bin);
  if (bin > last) {
    const measured = rows.bins.flatMap(([n, u]) =>
      n >= show && u !== null && finite(u) ? [u] : [],
    );
    if (!measured.length) return null;
    usd = Math.min(usd, Math.max(...measured));
  }
  return finite(usd) && usd >= 0 ? usd : null;
}

/** What one model earns in one load bin. `axis` given: Your Mac fills a thin row (fillOf). */
export function cellOf(
  rows: ModelRows | undefined,
  bin: number,
  basis: Basis,
  axis?: Axis,
): Cell {
  if (!rows)
    return { kind: 'none', usd: null, count: 0, borrowed: false, absent: true };
  const [count, usd] = rows.bins[bin] ?? [0, null];
  const { show, win } = needs(basis);
  const base = { count, borrowed: rows.borrowed, absent: false };
  if (count >= show && usd !== null && finite(usd) && usd >= 0)
    // Same-chip numbers are never firm: where a model has both rows they differ from its own
    // class's by a median 34% (scope-1.61 evidence A9).
    return {
      ...base,
      kind: count >= win && !rows.borrowed ? 'firm' : 'rough',
      usd,
      ...(rows.drops?.[bin] ? { drop: true } : {}),
    };
  const fill = basis === 'own' && axis ? fillOf(rows, bin, axis) : null;
  if (fill !== null) return { ...base, kind: 'rough', usd: fill, filled: true };
  return { ...base, kind: count > 0 ? 'few' : 'none', usd: null };
}

/** The winners of a row, as indexes into `cells`: firm numbers only, at least two to compare,
 * the top one (and any within RULES.tie of it, or exactly equal). A top of $0 names nobody. */
export function bestOf(cells: readonly (Cell | null)[]): number[] {
  const firm = cells.flatMap((cell, i) =>
    cell && cell.kind === 'firm' && cell.usd !== null
      ? [[i, cell.usd] as const]
      : [],
  );
  if (firm.length < RULES.minFirm) return [];
  const top = Math.max(...firm.map(([, usd]) => usd));
  if (!(top > 0)) return [];
  // A hair of slack, so an exact tie names both.
  return firm
    .filter(([, usd]) => top - usd <= top * RULES.tie + 1e-12)
    .map(([i]) => i);
}

// -- Right now and usual load ------------------------------------------------------------------

type NowFields = Pick<
  NetworkViewModel,
  'fits' | 'pressureNow' | 'pressureNowAt' | 'pressureNowSource'
>;

/** A model's load now (requests per warm Mac): the app's own capacity reading for 5 minutes,
 * the hosted file's for 3 hours, else null (not known). null too for a model this Mac can't
 * run. */
export function loadNow(
  model: NowFields | undefined,
  now: number,
): number | null {
  if (!model || model.fits === false) return null;
  const { pressureNow: load, pressureNowAt: at } = model;
  if (!finite(load) || load < 0 || !finite(at)) return null;
  const age = now - at;
  const limit =
    model.pressureNowSource === 'live' ? LIVE_NOW_SECONDS : FILE_NOW_SECONDS;
  return age > -CLOCK_SLACK_SECONDS && age < limit ? load : null;
}

export type Usual = { lo: number; hi: number; hours: number };

/** Where a model's load sat in 9 of 10 hours of the last week, from the hourly series the
 * network view brings (`start` is its first slot, UTC seconds): the 5th to the 95th percentile
 * of the last 168 complete hours (the current, partial hour is left out). null: fewer than
 * RULES.usualMinHours hours with a reading. */
export function usualLoad(
  start: number,
  series: readonly (number | null)[] | undefined,
  now: number,
): Usual | null {
  const end = Math.floor(now / 3600) * 3600;
  const values: number[] = [];
  (series ?? []).forEach((value, i) => {
    const at = start + i * 3600;
    if (
      value !== null &&
      finite(value) &&
      value >= 0 &&
      at < end &&
      at >= end - 168 * 3600
    )
      values.push(value);
  });
  if (values.length < RULES.usualMinHours) return null;
  values.sort((a, b) => a - b);
  const n = values.length;
  return {
    lo: values[Math.floor(0.05 * n)],
    hi: values[Math.max(0, Math.floor(0.95 * n) - 1)],
    hours: n,
  };
}

/** A usual load in the narrow cell: two decimals under 0.1, else one ("0.03", "0.6", "2.2"). */
const usualNumber = (x: number) =>
  x < 0.1 ? x.toFixed(2) : x.toFixed(1).replace(/\.0$/, '');

/** "0.1–0.6" (one number when both ends read the same); on demand per Mac "0.8–3¢". */
export function usualText(usual: Usual, axis: Axis = LOAD_AXIS): string {
  const number =
    axis.kind === 'worth'
      ? (x: number) => axis.text(x).replace('¢', '')
      : usualNumber;
  const lo = number(usual.lo),
    hi = number(usual.hi);
  const unit = axis.kind === 'worth' ? '¢' : '';
  return lo === hi ? `${lo}${unit}` : `${lo}–${hi}${unit}`;
}

// -- The table ---------------------------------------------------------------------------------

export type RowKey = 'now' | 'usual' | number;
export type TableCell = {
  /** `${model}:${row}`, the tapped cell's identity. */
  key: string;
  model: string;
  row: RowKey;
  /** null: Right now's load is not known, or the usual row. */
  cell: Cell | null;
  best: boolean;
  /** Right now: the model's load. */
  load: number | null;
  /** Usual load: null when there are too few hours. */
  usual: Usual | null;
  /** Right now only: the model's expected pay (lib/expected-pay), $/h, else null. It is shown
   * in place of the band's measured average, which is history, not now. */
  estimate: number | null;
  /** The expected pay behind `estimate`, for its range and words. */
  expected: Expected | null;
};
export type Answer = { winners: string[]; usd: number };
/** Each model's level now and usual level on a table's axis, when they come from elsewhere than
 * the network view's request loads (Your Mac's demand per Mac: ownLevels). */
export type Levels = {
  now: (id: string) => number | null;
  usual: (id: string) => Usual | null;
};
export type CompareTable = {
  /** What the rows are measured in. */
  axis: Axis;
  ids: string[];
  now: TableCell[];
  rows: { bin: number; cells: TableCell[] }[];
  usual: TableCell[];
  /** Every model's cell in every bin, `grid[model][bin]` (the chart also draws the first). */
  grid: Cell[][];
  /** The model that pays most right now, when that is a firm comparison. */
  answer: Answer | null;
  anyBest: boolean;
  anyRough: boolean;
  /** Some Your Mac row shows a filled number (fillOf). */
  anyFilled: boolean;
  /** The models whose column shows the same chip's any-memory numbers (starred). */
  borrowed: Set<string>;
  /** Some Right now cell shows an expected pay. */
  anyEstimate: boolean;
};

type ViewFields = {
  status: string;
  start: number;
  models: readonly (NowFields & Pick<NetworkViewModel, 'id' | 'pressure'>)[];
};

/** The table rows worth a line: from the first to the last row where some model shows a number.
 * A row of dashes at either end is a demand no model runs at (Andrew, Oct 28: "extremely sparse");
 * an empty row between two with numbers stays, so the steps keep their order. All rows when none
 * has a number (the empty state reads the same as before). */
export function shownRows(rows: CompareTable['rows']): CompareTable['rows'] {
  const has = rows.map((r) =>
    r.cells.some((c) => c.cell?.kind === 'firm' || c.cell?.kind === 'rough'),
  );
  const first = has.indexOf(true);
  return first < 0 ? rows : rows.slice(first, has.lastIndexOf(true) + 1);
}

export function buildTable(input: {
  ids: readonly string[];
  rows: RowSource;
  basis: Basis;
  view: ViewFields | null | undefined;
  now: number;
  /** Each column's expected pay (lib/expected-pay), in `ids` order: Right now shows it in place
   * of a measured band. Left out: Right now shows the measured band. */
  expected?: readonly (Expected | null | undefined)[];
  /** The rows' axis; request load when left out. */
  axis?: Axis;
  /** Right now's and the usual level on that axis; the network view's loads when left out. */
  levels?: Levels;
}): CompareTable {
  const { ids, rows, basis, now, expected, axis = LOAD_AXIS, levels } = input;
  const view = input.view?.status === 'ok' ? input.view : null;
  const empty = (model: string, row: RowKey): TableCell => ({
    key: `${model}:${row}`,
    model,
    row,
    cell: null,
    best: false,
    load: null,
    usual: null,
    estimate: null,
    expected: null,
  });
  const mark = (cells: TableCell[]) => {
    const best = bestOf(cells.map((c) => c.cell));
    cells.forEach((c, i) => (c.best = best.includes(i)));
    return best;
  };
  const grid = ids.map((id) =>
    Array.from({ length: axis.edges.length }, (_, bin) =>
      cellOf(drops(rows.get(id), basis), bin, basis, axis),
    ),
  );

  const nowCells = ids.map((id, j) => {
    const load = levels
      ? levels.now(id)
      : loadNow(
          view?.models.find((m) => m.id === id),
          now,
        );
    const cell = load === null ? null : grid[j][binOf(load, axis)];
    const e = expected?.[j] ?? null;
    return {
      ...empty(id, 'now'),
      load,
      cell,
      estimate: e ? e.usdPerHour : null,
      expected: e,
    };
  });
  // Right now is ranked on the expected pay when any model has one (not the rough network tier,
  // which never drives a switch), else on the measured bands as before; two numbers are needed
  // to name a winner. The two are different bases, so they are never mixed.
  const anyExpected = nowCells.some((tc) => tc.expected);
  const rank = nowCells.map((tc) =>
    anyExpected
      ? tc.expected?.switchable
        ? tc.expected.usdPerHour
        : null
      : tc.cell && tc.cell.kind === 'firm'
        ? tc.cell.usd
        : null,
  );
  const ranked = rank.flatMap((usd, i) => (usd === null ? [] : [i]));
  const top = Math.max(0, ...ranked.map((i) => rank[i] ?? 0));
  const winners =
    ranked.length >= RULES.minFirm && top > 0
      ? ranked.filter((i) => top - (rank[i] ?? 0) <= top * RULES.tie + 1e-12)
      : [];
  nowCells.forEach((c, i) => (c.best = winners.includes(i)));

  const bodyRows = ROW_BINS.map((bin) => {
    const cells = ids.map((id, j) => ({
      ...empty(id, bin),
      cell: grid[j][bin],
    }));
    mark(cells);
    return { bin, cells };
  });

  const usual = ids.map((id) => ({
    ...empty(id, 'usual'),
    usual: levels
      ? levels.usual(id)
      : view
        ? usualLoad(
            view.start,
            view.models.find((m) => m.id === id)?.pressure,
            now,
          )
        : null,
  }));

  const colored = [...nowCells, ...bodyRows.flatMap((r) => r.cells)];
  return {
    axis,
    ids: [...ids],
    now: nowCells,
    rows: bodyRows,
    usual,
    grid,
    answer: winners.length
      ? {
          winners: winners.map((i) => ids[i]),
          usd: top,
        }
      : null,
    anyBest: colored.some((c) => c.best),
    anyRough: colored.some(
      (c) => c.cell?.kind === 'rough' && !c.cell.filled && c.estimate === null,
    ),
    anyFilled: colored.some((c) => !!c.cell?.filled && c.estimate === null),
    borrowed: new Set(
      basis === 'pool' ? ids.filter((id) => rows.get(id)?.borrowed) : [],
    ),
    anyEstimate: nowCells.some((c) => c.estimate !== null),
  };
}

// -- Words -------------------------------------------------------------------------------------

type Part = { text: string; strong?: boolean };

/** The sentence on top, as parts (names strong): "Right now, Gemma 4 pays most: about 7.2¢
 * per warm hour." null unless right now is a firm comparison. */
export function answerParts(
  answer: Answer | null,
  name: (id: string) => string,
  basis: Basis,
): Part[] | null {
  if (!answer) return null;
  const names = answer.winners.map(name);
  const parts: Part[] = [{ text: 'Right now, ' }];
  names.forEach((n, i) => {
    if (i > 0) parts.push({ text: i === names.length - 1 ? ' and ' : ', ' });
    parts.push({ text: n, strong: true });
  });
  parts.push({
    text: `${names.length === 1 ? ' pays most' : ' pay about the same'}${
      basis === 'own' ? ' on your Mac' : ''
    }: about ${payText(answer.usd)} per hour serving.`,
  });
  return parts;
}

/** This Mac has its own pay curve for a model (native/demand_curves.py, fitted to its warm
 * half-hours): as many steady half-hours as its own zones need (pay-zones ownZones). */
export const hasOwnCurve = (
  curves: Record<string, { periods?: unknown }> | null | undefined,
  model: string,
) => {
  const p = curves?.[model]?.periods;
  return finite(p) && p >= MIN_OWN_PERIODS;
};

/** The basis the chart opens on when the viewer has not picked one: Your Mac once this Mac has
 * its own curve for any model (Andrew, Oct 20: "the default ... should be your Mac"); else Macs
 * like yours. `curves` is payCurves.models. */
export function defaultBasis(
  curves: Record<string, { periods?: unknown }> | null | undefined,
): Basis {
  const own = Object.keys(curves ?? {}).filter((id) => hasOwnCurve(curves, id));
  return own.length >= 1 ? 'own' : 'pool';
}

/** The one line that explains the numbers, under the heading. */
export const explainText = (basis: Basis, axis: Axis = LOAD_AXIS) =>
  basis === 'own'
    ? axis.kind === 'worth'
      ? 'Pay per hour serving this Mac earned with each model, by demand. Demand is what a model’s requests are worth per Mac serving it, an hour, at list price.'
      : 'Pay per hour serving this Mac earned with each model, at each load. Load is requests per Mac serving it.'
    : axis.kind === 'worth'
      ? 'Estimated pay per hour serving for Macs like yours, by model and demand. Demand is what a model’s requests are worth per Mac serving it, an hour, at list price.'
      : 'Estimated pay per hour serving for Macs like yours, by model and load. Load is requests per Mac serving it.';

/** What kind of money the numbers are, and how far back: confirmed pay is never mixed with
 * estimates. Macs like yours names no day count: the hosted file's look-back is the site's to
 * change (7 days, moving to 31) and the app has no field that says which. */
export const sourceText = (basis: Basis, days: OwnSpan = OWN_DAYS) =>
  basis === 'own'
    ? `Paid credits on this Mac, ${spanText(days)}.`
    : 'Public list-price estimates, not pay.';

export type DetailContext = {
  basis: Basis;
  /** The model's name. */
  name: string;
  cell: TableCell;
  /** 'M5 Pro' for the same-chip wording. */
  chip?: string | null;
  /** Your Mac's look-back in days; null: all of its history; 'fix': since PAY_EPOCH. */
  days?: OwnSpan;
  /** The network view (loads, usual loads) has loaded; false: say it is not there yet. */
  live?: boolean;
  /** The table's axis (CompareTable.axis); request load when left out. */
  axis?: Axis;
};

/** Right now's expected pay, with the load (or demand) this model is at. */
function nowText(name: string, tc: TableCell, axis: Axis): string {
  const e = tc.expected;
  if (!e) return `${name}: no expected pay yet.`;
  const load =
    tc.load === null
      ? ''
      : axis.kind === 'worth'
        ? ` Demand on it is ${axis.text(tc.load)} per Mac.`
        : ` It is at load ${loadText(tc.load)}.`;
  return `${expectedWords(name, e)}${load}`;
}

/** The reason or the evidence for one tapped number, in a line or two. */
export function detailText({
  basis,
  name,
  cell: tc,
  chip,
  days = OWN_DAYS,
  live = true,
  axis = LOAD_AXIS,
}: DetailContext): string {
  const worth = axis.kind === 'worth';
  const level = worth ? 'demand' : 'load';
  if (tc.row === 'usual')
    return tc.usual
      ? `${name}: usual ${level} ${bandName(1, { ...axis, edges: [0, tc.usual.lo, tc.usual.hi] })}. Where it sat in 9 of 10 hours this week.`
      : live
        ? `${name}: no usual ${level} yet. It needs ${RULES.usualMinHours} hours of readings this week.`
        : `${name}: no usual ${level} yet. ${worth ? 'Demand' : 'Load'} history has not arrived.`;
  if (tc.expected) return nowText(name, tc, axis);
  const c = tc.cell;
  if (!c) return `${name}: ${level} right now is not known.`;
  const own = basis === 'own';
  const { show, win } = needs(basis);
  const at =
    tc.row === 'now'
      ? `${name} is at ${levelWords(axis, tc.load ?? 0)} right now`
      : `${name} at ${rowWords(axis, tc.row)}`;
  const same = chip
    ? `all ${chip} Macs, any memory size`
    : 'Macs of the same chip, any memory size';
  const evidence = own
    ? `${hoursText(c.count)} on your Mac`
    : `${c.count} readings (${hoursShort(c.count, basis)})`;
  // Half-hours needed, as the hours they are on Your Mac.
  const need = (n: number) => (own ? `${n / 2} hours` : `${n}`);
  const price = `about ${payText(c.usd ?? 0)} per hour serving`;
  // A number below one at a lower load says why (drops).
  const drop = c.drop
    ? worth
      ? ' Less than at a lower demand.'
      : ' Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.'
    : '';
  if (c.kind === 'firm')
    return `${at}: ${price}. ${evidence}.${drop}${
      tc.best
        ? tc.row === 'now'
          ? ' Best right now.'
          : ` Best at this ${level}.`
        : ''
    }`;
  if (c.filled)
    return `${at}: ${price}, an estimate. ${
      c.count ? `Only ${evidence} here, so it` : 'Your Mac has not run it here, so it'
    } is ${name}’s pay per unit of ${level} on your Mac times this row’s ${level}.`;
  if (c.kind === 'rough')
    return c.borrowed
      ? `${at}: ${price}. From ${same}. ${evidence}.${drop}`
      : `${at}: ${price}. A rough guess: only ${evidence}, ${need(win)} needed to count as best.${drop}`;
  if (c.kind === 'few')
    return own
      ? `${at}: no number yet. Only ${evidence}, ${need(show)} needed.`
      : `${at}: no number yet. Only ${c.count} of ${show} readings${
          c.borrowed ? `, from ${same}` : ''
        }.`;
  if (c.absent)
    return own
      ? `${name}: no data. Your Mac has not run this model ${
          days === null
            ? 'yet'
            : days === 'fix'
              ? spanText(days)
              : `in the ${spanText(days)}`
        }.`
      : `${name}: no data. No Macs of your class run this model.`;
  return own
    ? `${at}: no data. Your Mac has not run it at this ${level}.`
    : `${at}: no data. Not seen at this load lately${
        c.borrowed ? `, in ${same}` : ''
      }.`;
}

/** A cell's name for a screen reader. */
export function cellLabel(
  name: string,
  tc: TableCell,
  basis: Basis = 'pool',
  axis: Axis = LOAD_AXIS,
): string {
  if (tc.row === 'usual')
    return `${name}, usual ${axis.kind === 'worth' ? 'demand' : 'load'}: ${
      tc.usual
        ? bandName(1, { ...axis, edges: [0, tc.usual.lo, tc.usual.hi] })
        : 'not enough data'
    }`;
  const row = tc.row === 'now' ? 'right now' : rowWords(axis, tc.row);
  const c = tc.cell;
  if (tc.expected)
    return `${name}, ${row}: about ${payText(tc.expected.usdPerHour)} per hour serving, expected, ${rangeText(tc.expected)}${tc.best ? ', best' : ''}`;
  if (!shown(c)) return `${name}, ${row}: no number`;
  return `${name}, ${row}: ${payText(c.usd)} per hour serving${
    tc.best
      ? ', best'
      : c.filled
        ? ', estimate from your pay at other levels'
        : c.kind === 'rough'
        ? `, rough guess, ${hoursShort(c.count, basis)} of data`
        : ''
  }`;
}

// -- Names -------------------------------------------------------------------------------------

const SIZE = /^(\d+(\.\d+)?[BM]|A\d+B|E\d+B)$/i;

/** Column heads for these models: each one's one display name, as Models' table above and the
 * home write it ("Gemma 4 26B"; the 1.62 review found "Gemma 4" here), with the quantization
 * only where two columns would read the same (distinctLabels). */
export function columnNames(
  ids: readonly string[],
  label: (id: string) => string,
): Record<string, string> {
  const name = distinctLabels([...ids], label);
  return Object.fromEntries(ids.map((id) => [id, name(id)]));
}

/** A column head that wraps only where it has to: the words of a name stay together (no-break
 * spaces and hyphens), and a size ("26B") may drop to a second line. */
export function headText(name: string): string {
  const words = name.split(' ');
  return words
    .map((word, i) => {
      const text = word.replace(/-/g, '\u2011');
      if (i === 0) return text;
      return (SIZE.test(word) ? ' ' : '\u00a0') + text;
    })
    .join('');
}

// -- Which models are the columns --------------------------------------------------------------

/** The models the table can show: those a source has rows for, less those this Mac can't run
 * (their any-memory numbers would only mislead) unless it has run them itself. */
export function candidateIds(input: {
  pool: RowSource;
  own: RowSource;
  view:
    | {
        status: string;
        models: readonly Pick<NetworkViewModel, 'id' | 'fits'>[];
      }
    | null
    | undefined;
}): string[] {
  const ids = new Set([...input.pool.keys(), ...input.own.keys()]);
  if (input.view?.status === 'ok')
    for (const m of input.view.models)
      if (m.fits === false && !input.own.has(m.id)) ids.delete(m.id);
  return [...ids];
}

/** Readings behind a model's numbers above the first bin: how much the public file knows. */
export function weightOf(rows: ModelRows | undefined): number {
  return (rows?.bins ?? []).reduce((sum, [n], i) => sum + (i > 0 ? n : 0), 0);
}

/** The columns: what the viewer picked (if still on offer), else the models this Mac serves,
 * then those with the most readings. A model asked for by a link comes first. At most
 * MAX_COLUMNS. `has`: the models the source being shown has numbers for; the default columns
 * come from those (Your Mac shows what it has run, not four columns of dashes). */
export function pickColumns(input: {
  candidates: readonly string[];
  weight: (id: string) => number;
  serving: readonly string[];
  saved?: readonly string[] | null;
  focus?: string | null;
  has?: (id: string) => boolean;
}): string[] {
  const { candidates, focus } = input;
  const offered = new Set(candidates);
  const saved = (input.saved ?? []).filter((id) => offered.has(id));
  const withData = input.has ? candidates.filter(input.has) : candidates;
  const ranked = [...(withData.length ? withData : candidates)].sort((a, b) => {
    const serves =
      Number(input.serving.includes(b)) - Number(input.serving.includes(a));
    return serves || input.weight(b) - input.weight(a) || a.localeCompare(b);
  });
  const out = [...new Set(saved.length ? saved : ranked)].slice(0, MAX_COLUMNS);
  if (focus && offered.has(focus) && !out.includes(focus)) {
    out.unshift(focus);
    out.length = Math.min(out.length, MAX_COLUMNS);
  }
  return out;
}

// -- The chart behind "Show as chart" ----------------------------------------------------------

/** A flat step per load bin where there is a number, so a line stops where the data stops (the
 * fitted curve cannot flatten: scope-1.61 section 2). Positions are fractions: x along the
 * Model demand bar's log scale (0 to 1, the last bin ending at BAR_MAX), y of `yMax`. */
export type ChartPlan = {
  ticks: number[];
  yMax: number;
  /** Decimals on the dollar ticks. */
  digits: number;
  xTicks: { load: number; x: number }[];
  /** Firm numbers only, full thickness (Andrew, Oct 18: rough ones confused more than they
   * told); a rough number still shows, gray, in the table. */
  steps: {
    model: number;
    bin: number;
    x0: number;
    x1: number;
    y: number;
    usd: number;
  }[];
  /** The riser between a model's neighbouring firm bins. */
  joins: { model: number; x: number; y0: number; y1: number }[];
  /** Each model at its load now, at its expected pay; else on its step when that is firm, else
   * on its curve. The axis is set by the measured lines, not the rings. */
  rings: {
    model: number;
    x: number;
    y: number;
    usd: number;
    load: number;
    /** Above the axis's top: drawn at the top with its value beside it, so one model's high
     * expected pay never squashes every measured line (Andrew, Oct 27). */
    above: boolean;
  }[];
  /** Each model's fitted curve (fitCurve), dotted, as [x, y] points from load 0 to the end. */
  curves: { model: number; points: [number, number][] }[];
  empty: boolean;
};

/** A model's line of best fit (Andrew, Oct 18: "less reliant on data and more reliant on
 * assumptions"): pay = level x (load + FLOOR) ^ exponent, the shape the Manager's pay curves use
 * (native/demand_curves.py), flat from load TOP, where those curves stop adding pay. */
export type Fit = { level: number; exponent: number; hours: number };
export const FIT = {
  /** The exponent every model is pulled toward: demand_curves' shared fits run 0.53 to 0.65. */
  exponent: 0.6,
  /** That pull, as a share of the fit's whole weight: 1 = the shared exponent counts as much as
   * every number together. Without it a pure power line overshoots, since pay flattens at high
   * load (Gemma on Andrew's Mac: 18 then 19 cents from load 1 up, the bare fit said 44 at 2). */
  pull: 1,
  floor: 0.01,
  top: 2,
  /** Hours given to each band of the Manager's own curve, the assumption under every fit. */
  priorHours: 0.5,
};
export type FitPoint = { load: number; usd: number; hours: number };
export const bandMiddle = (bin: number) =>
  (EDGES[bin] + (EDGES[bin + 1] ?? BAR_MAX)) / 2;
const shape = (load: number) =>
  Math.log(Math.min(Math.max(0, load), FIT.top) + FIT.floor);

/** Weighted least squares on log pay, the exponent pulled toward FIT.exponent. Each point
 * weighs its hours x its pay, so the fit follows the bands where the money is, not the many
 * near-$0 hours at the lowest loads. Points at $0 carry no log and are left out. Null with no
 * points. */
export function fitCurve(points: readonly FitPoint[]): Fit | null {
  let sw = 0,
    sx = 0,
    sy = 0,
    sxx = 0,
    sxy = 0,
    hours = 0;
  for (const p of points) {
    if (!(p.usd > 0) || !(p.hours > 0) || !finite(p.load)) continue;
    hours += p.hours;
    const x = shape(p.load),
      y = Math.log(p.usd),
      w = p.hours * p.usd;
    sw += w;
    sx += w * x;
    sy += w * y;
    sxx += w * x * x;
    sxy += w * x * y;
  }
  if (sw <= 0) return null;
  // [sw sx; sx sxx+pull*sw] [a; e] = [sy; sxy + pull*sw*e0]
  const a11 = sw,
    a12 = sx,
    a22 = sxx + FIT.pull * sw,
    b1 = sy,
    b2 = sxy + FIT.pull * sw * FIT.exponent;
  const det = a11 * a22 - a12 * a12;
  if (!(Math.abs(det) > 1e-12)) return null;
  const a = (b1 * a22 - a12 * b2) / det,
    e = (a11 * b2 - a12 * b1) / det;
  return { level: Math.exp(a), exponent: e, hours };
}

/** The fit's pay at a load, flat from FIT.top. */
export const fitAt = (fit: Fit, load: number) =>
  fit.level *
  (Math.min(Math.max(0, load), FIT.top) + FIT.floor) ** fit.exponent;

/** What the chart draws dotted for a column: a fit, or any pay-at-a-load function (the
 * estimate, lib/pay-estimate). */
export type Curve = Fit | ((load: number) => number | null) | null;
export function curveAt(curve: Curve | undefined, load: number): number | null {
  if (!curve) return null;
  const usd = typeof curve === 'function' ? curve(load) : fitAt(curve, load);
  return usd !== null && finite(usd) && usd >= 0 ? usd : null;
}

/** Every number a model has, as points for its fit: each source's bins at their middles, in
 * hours (`perHour` readings make an hour: 6 ten-minute windows for the network's rows, 2
 * half-hours for this Mac's), times the source's `weight` (the same chip's rows, which run a
 * median 34% off, count half). `prior` is the Manager's own curve for the model
 * (lib/model-pay.ts payEstimator), given FIT.priorHours a band, so a model with few numbers
 * leans on it. */
export function fitPoints(
  sources: readonly {
    rows: ModelRows | undefined;
    perHour: number;
    weight?: number;
  }[],
  prior?: ((load: number) => number | null) | null,
): FitPoint[] {
  const out: FitPoint[] = [];
  for (const { rows, perHour, weight = 1 } of sources) {
    if (!rows) continue;
    const w = (rows.borrowed ? 0.5 : 1) * weight;
    rows.bins.forEach(([count, usd], bin) => {
      if (count > 0 && usd !== null && finite(usd))
        out.push({ load: bandMiddle(bin), usd, hours: (count / perHour) * w });
    });
  }
  if (prior)
    for (let bin = 0; bin < BIN_COUNT; bin++) {
      const load = bandMiddle(bin);
      if (load > FIT.top) continue;
      const usd = prior(load);
      if (usd !== null && finite(usd) && usd > 0)
        out.push({ load, usd, hours: FIT.priorHours });
    }
  return out;
}

export type Reading = { model: string; usd: number; measured: boolean };
/** What the chart says at one load, for the readout under the pointer: each model's firm
 * number when the load's band has one, else its fit. */
export function readAt(
  table: CompareTable,
  fits: readonly Curve[],
  load: number,
): Reading[] {
  const bin = binOf(load, table.axis);
  return table.ids.flatMap((model, j): Reading[] => {
    const c = table.grid[j]?.[bin];
    if (c && shown(c) && c.kind === 'firm')
      return [{ model, usd: c.usd, measured: true }];
    const usd = curveAt(fits[j], load);
    return usd !== null ? [{ model, usd, measured: false }] : [];
  });
}

/** The load at a position on the bar's scale (barPosition's inverse). */
export const loadAtPosition = (x: number) => LOAD_AXIS.at(x);

/** Axis ticks with at most five steps, on 1, 2, 2.5 or 5 times a power of ten. */
export function yTicks(max: number): number[] {
  const want = Math.max(max, 0.01) * 1.05;
  let step = 1;
  search: for (let scale = 0.001; scale < 1e9; scale *= 10)
    for (const m of [5, 10, 20, 25, 50]) {
      if (Math.ceil(want / (m * scale)) <= 5) {
        step = m * scale;
        break search;
      }
    }
  const n = Math.ceil(want / step);
  return Array.from({ length: n + 1 }, (_, i) => Number((i * step).toFixed(6)));
}

export function chartPlan(
  table: CompareTable,
  fits: readonly Curve[] = [],
): ChartPlan {
  const firm = (c: Cell): c is NumberCell => shown(c) && c.kind === 'firm';
  // A floor of 0.5¢, so a chart of low pay still fills its height.
  let high = 0.005;
  for (const cells of table.grid)
    for (const c of cells) if (firm(c)) high = Math.max(high, c.usd);
  for (const f of fits) high = Math.max(high, curveAt(f, FIT.top) ?? 0);
  const ticks = yTicks(high);
  const yMax = ticks[ticks.length - 1];
  const y = (usd: number) => Math.min(usd, yMax) / yMax;
  const steps: ChartPlan['steps'] = [];
  const joins: ChartPlan['joins'] = [];
  const { axis } = table;
  table.grid.forEach((cells, model) => {
    let before: { bin: number; y: number } | null = null;
    cells.forEach((c, bin) => {
      if (!firm(c)) return;
      const x0 = axis.position(axis.edges[bin]);
      const x1 = axis.position(axis.edges[bin + 1] ?? axis.max);
      steps.push({ model, bin, x0, x1, y: y(c.usd), usd: c.usd });
      if (before && before.bin === bin - 1)
        joins.push({ model, x: x0, y0: before.y, y1: y(c.usd) });
      before = { bin, y: y(c.usd) };
    });
  });
  // 48 points along the bar's scale draw a smooth curve at any width.
  const curves: ChartPlan['curves'] = [];
  fits.forEach((f, model) => {
    if (!f || model >= table.ids.length) return;
    const points: [number, number][] = [];
    for (let i = 0; i <= 48; i++) {
      const x = i / 48;
      const usd = curveAt(f, axis.at(x));
      if (usd !== null) points.push([x, y(usd)]);
    }
    if (points.length > 1) curves.push({ model, points });
  });
  const rings: ChartPlan['rings'] = [];
  table.now.forEach((tc, model) => {
    if (tc.load === null) return;
    // The expected pay first: the ring says where the model is, and what it pays, now.
    const usd =
      tc.estimate !== null
        ? tc.estimate
        : tc.cell && firm(tc.cell)
          ? tc.cell.usd
          : curveAt(fits[model], tc.load);
    if (usd !== null)
      rings.push({
        model,
        x: axis.position(tc.load),
        y: y(usd),
        usd,
        load: tc.load,
        above: usd > yMax,
      });
  });
  return {
    ticks,
    yMax,
    digits: ticks.some((t) => Math.abs(t * 100 - Math.round(t * 100)) > 1e-6)
      ? 3
      : 2,
    xTicks: axis.ticks.map((load) => ({ load, x: axis.position(load) })),
    steps,
    joins,
    rings,
    curves,
    empty: steps.length === 0 && curves.length === 0,
  };
}
