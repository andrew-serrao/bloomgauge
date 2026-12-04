/**
 * "Macs like yours" (B44; work/strategy-lab-2026-10-01/NETWORK-VIEW-SPEC.md, Andrew Oct 1).
 *
 * GET /api/network/view (native/network_view.py) gives this Mac's class only, per model, on one
 * hourly grid (`start` + `hours` UTC hours, the last slot being the current hour): the public
 * file's dedicated-Mac figures (B33's own ten-minute data for the last 24 h once it has a day),
 * the model's network demand, and this Mac's own paid $ and ready seconds per hour. The metrics
 * are computed here; nothing on this page is sent anywhere.
 *
 * Information, not advice: no ranking or "switch to" from public data, no $/day or $/month, no
 * other classes, no top-Mac figures, nothing per provider, no numbers for models that don't fit.
 *
 * One exception to "no other classes" (user JMe, Oct 2): for a model this Mac's class runs too
 * little (under 50 ten-minute windows), `standIn` names the most similar class with data
 * (native/similar_class.py) and that model's figures (its `standIn` true) are that class's,
 * labelled as theirs; $ figures come scaled to this Mac's memory bandwidth and are shown as a
 * range (standInRange). `standIn.ownData` false: this class has no data on any model yet.
 *
 * Several models (B51; work/strategy-lab-2026-10-01/MULTI-MODEL-ROW-SPEC.md, user JMe, Oct 2):
 * `multi` is this Mac's own class's rows for Macs offering 2 or more models, by Gemma in the set
 * (and 2 vs 3 or more models when both sides pass), plus only how many models this Mac offers and
 * whether one is a Gemma. Shown only for a Mac offering 2 or more (multiRowFor); never the exact
 * set, never a stand-in class's. An older backend or file has none: nothing new shows.
 *
 * Loaded Macs only (Andrew, Oct 3: count only Macs that have the model loaded and can serve; the
 * site's file from Oct 3): each hour's `method` says how its Macs were counted, 'loaded' (only Macs
 * with the model loaded; their idle time counts as $0) or 'legacy' (the older figures, which also
 * counted Macs that offered the model without it loaded, as $0); the several-models rows carry
 * theirs. `loaded.share` is, per class, the share of Mac time that counted as loaded. The page
 * labels its figures with methodNote, and where no Macs of the class have the model loaded
 * (noLoadedMacs) says so instead of showing $0. An older backend or file: no labels, as before.
 * $ figures never use a 'legacy' hour or several-models row (Andrew, Oct 6, after a 'legacy'
 * Qwen 3.5 9B figure read 10x Gemma's): readModelLoaded drops those hours' $ (loadedPay) and
 * readViewMulti those rows, so every $ on the page counts only Macs with the model loaded.
 */
import type { StandIn } from './similar-class';

export type Series = (number | null)[];
export type OwnHour = [hour: number, usd: number, readySeconds: number];
/** How a figure's Macs were counted (network_view.METHODS): 'loaded', only Macs with the model
 * loaded and able to serve; 'legacy', the older figures that also counted Macs offering the model
 * with it not loaded (as $0). */
export type Method = 'loaded' | 'legacy';
export const isMethod = (v: unknown): v is Method =>
  v === 'loaded' || v === 'legacy';

export type NetworkViewModel = {
  id: string;
  fits: boolean;
  /** Why a model doesn't fit (darkbloom_setup.fits): 'memory', 'size' or 'capabilities'. */
  why: string | null;
  priced?: boolean;
  cls?: string | null;
  fallback?: boolean;
  /** Figures from the view's stand-in class (NetworkView.standIn). */
  standIn?: boolean;
  publishedHours?: number;
  macs?: Series;
  reqH?: Series;
  reqMed?: Series;
  zero?: Series;
  usdH?: Series;
  usdNext?: Series;
  /** Per slot: 1 = from B33, the class's OTHER Macs (this Mac left out); 0 = the file's. */
  local?: number[];
  pressure?: Series;
  warm?: Series;
  pressureNow?: number | null;
  pressureNowAt?: number | null;
  pressureNowSource?: 'live' | 'file' | null;
  own?: OwnHour[];
  /** Per slot: how that hour's Macs were counted; null: unknown (an older file) or no row. */
  method?: (Method | null)[];
  /** Per slot, in BloomGauge's own hours (`local` 1): the other Macs of the class with the model
   * loaded, per 10-minute window on average; null elsewhere. */
  loadedMacs?: Series;
};

export type NetworkView = {
  status: 'ok' | 'waiting' | 'no-class';
  /** Starting curves by model (display only; startingCurveFor), as the zones view carries them:
   * the Network table reads them for a model this Mac has no outlook row for. */
  startingCurves?: unknown;
  at: number;
  cell: string | null;
  chip: string | null;
  memoryGB: number | null;
  hosted: {
    ready: boolean;
    generatedAt: number | null;
    fetchedAt: number | null;
    error: string | null;
    triedAt: number | null;
    nextTry: number | null;
  };
  /** B33 (this app's own ten-minute readings) covers `hours` of the grid, from `since`. */
  local: { used: boolean; since: number | null; hours?: number };
  catalog: boolean;
  start: number;
  hours: number;
  currentModel: string | null;
  /** Every model this Mac advertises now; absent from an older backend. */
  currentModels?: string[] | null;
  /** The class whose figures the models marked `standIn` show (scaled $). ownData: this Mac's
   * class has data on some model (the label is then per model). */
  standIn?: (StandIn & { label: string; ownData: boolean }) | null;
  /** Several models: null/absent when the file (or backend) has no such field. */
  multi?: NetworkViewMulti | null;
  /** Loaded Macs only (Oct 3): the hour the site began counting that way, and per class (this
   * Mac's, its chip at any memory, its stand-in's) the share of Mac time that counted as loaded.
   * null/absent: an older backend or file. */
  loaded?: NetworkViewLoaded | null;
  /** When the hosted file's pay began to stand on a change (its epoch.at, Unix seconds): the
   * 7-day averages start there, never reaching back into the old pay. null/absent: none. */
  payEpoch?: number | null;
  models: NetworkViewModel[];
};
export type NetworkViewLoaded = {
  firstHour: number | null;
  share: Record<string, number>;
};

export type MultiCount = 'all' | '2' | '3+';
/** One published row: Macs of the class offering 2+ models, Gemma in the set or not, all of
 * them or only those with 2 / 3 or more models. $/h at list price per Mac (idle Macs $0), the
 * mean and median over its ten-minute windows; paid: share of Mac-windows with a request. */
export type MultiRow = {
  gemma: boolean;
  count: MultiCount;
  windows: number;
  macs: number;
  usdH: number;
  usdHMedian: number | null;
  paid: number;
  topModel: string | null;
  topModelShare: number | null;
  /** How its Macs were counted; absent: not said (an older file). */
  method?: Method;
};
export type NetworkViewMulti = {
  cell: string;
  rows: MultiRow[];
  /** How many models this Mac offers and whether one is a Gemma (null: not known). */
  own: { models: number; gemma: boolean } | null;
  /** The hours the rows stand on: the file's time.multi_first_hour (its oldest several-models
   * window) to the end of time.last_hour (native multi_span); null when missing or invalid, and
   * never the file's first_hour (several-models collection began a day later). */
  since: number | null;
  until: number | null;
};

export const MIN_BIN_HOURS = 20; // metric 5: a demand level needs >= 20 class-hours
export const OWN_MIN_SECONDS = 1800; // metric 7: an hour counts with >= 30 ready minutes...
export const OWN_MIN_HOURS = 10; // ...and the comparison shows from 10 such hours
export const TYPICAL_DAYS = 7;
export const TYPICAL_MIN_DAYS = 3; // a typical-day hour (and "usual") needs 3 days of it
export const SPIKE_RATIO = 2;
export const RECENT_SECONDS = 3 * 3600; // "now" figures: the latest hour within 3 hours
/** Network demand bins (pressure = (active + queued) / warm Macs): [low, high). */
export const DEMAND_BINS: [number, number | null][] = [
  [0, 0.25],
  [0.25, 0.5],
  [0.5, 1],
  [1, 2],
  [2, null],
];

/** The spec's caveats, shown short next to the numbers they qualify. */
export const caveats = {
  listPrice:
    'Estimate at list price, not what you’ll be paid. Real pay depends on speed, verification, uptime and routing.',
  newcomer:
    'A Mac switching to this model usually earns less than this, at least at first.',
  dedicated: 'Only Macs that run this one model count.',
  gemma:
    'These numbers are for Macs running only this model. A Mac that offers other models besides Gemma still gets Gemma work, but less of it (about a third per hour in recent data), and earned about half as much overall.',
  base: 'Base rewards aren’t included (Earnings shows them).',
  spike: 'Spikes like this usually fade within 25 minutes.',
  fallback: (cls: string) =>
    `Too few ${classLabel(cls)} Macs run this model alone, so these numbers are for all ${chipOf(cls)} Macs, any memory.`,
  privacy:
    'Every Mac downloads the same public file. BloomGauge picks out your Mac’s class on this Mac and sends nothing about it.',
  standIn: (s: { label: string }) =>
    `${s.label}. Their $ figures are scaled to this Mac’s memory speed and shown as a range; real pay can be well outside it. This switches to your own class as soon as the network has enough of its Macs.`,
  standInModel: (s: { cell: string; for: string }, name: string) =>
    `Too few ${classLabel(s.for)} Macs run ${name} alone yet, so these figures are estimated from ${classLabel(s.cell)} Macs. Their $ figures are scaled to this Mac’s memory speed and shown as a range; real pay can be well outside it.`,
  multiGroup:
    'Figures are request pay at list prices; the base reward isn’t included. Macs are grouped only by whether Gemma is one of their models and by how many models they offer, never by the exact models. Idle Macs count as $0.',
  /** Shown per multiGemmaLower, at the count level it compared. */
  multiGemma: (level: MultiCount) =>
    level === 'all'
      ? 'In this class, Macs with Gemma among their models made less per hour than Macs without it.'
      : `In this class, Macs offering ${level === '2' ? '2 models' : '3 or more models'} with Gemma among them made less per hour than those without it.`,
  /** How the figures' Macs were counted (Andrew, Oct 3; methodNote). */
  loaded: 'From Macs that had the model loaded.',
  legacy:
    'Older figures: these also count Macs that offered the model without it loaded.',
  mixed: (loaded: number, hours: number) =>
    `${loaded} of these ${hours} hours are from Macs that had the model loaded; the others also count Macs that offered it without it loaded.`,
  /** Instead of $0 when no Macs of the class have the model loaded (noLoadedMacs). */
  noneLoaded: (cls: string | null, own = true) =>
    own
      ? 'No Macs like yours have this model loaded'
      : `No ${classLabel(cls)} Macs have this model loaded`,
  multiLoaded: 'From Macs that had one of their models loaded.',
  /** The panel's source line; with the Several models block it says what each part covers. */
  source: (several: boolean) =>
    several
      ? 'Public Darkbloom data. The model rows are Macs that run one model at a time (at least 3 Macs per hour); Several models covers Macs that offer more than one.'
      : 'Public Darkbloom data for Macs that run one model at a time, at least 3 Macs per hour.',
};

/** A stand-in's scaled $/h as the range shown: [low, high] (×0.6–1.7 by default). */
export function standInRange(
  usd: number | null,
  s: { low?: number; high?: number } | null | undefined,
): [number, number] | null {
  if (usd == null || !finite(usd)) return null;
  return [usd * (s?.low ?? 0.6), usd * (s?.high ?? 1.7)];
}

/** The view's stand-in, read defensively (an older backend has none). */
export function readViewStandIn(v: unknown): NetworkView['standIn'] {
  if (!v || typeof v !== 'object') return null;
  const s = v as Record<string, unknown>;
  const cls = /^M\d{1,2}( (Pro|Max|Ultra))?\|\d+$/;
  if (typeof s.cell !== 'string' || typeof s.for !== 'string') return null;
  if (!cls.test(s.cell) || !cls.test(s.for) || typeof s.label !== 'string')
    return null;
  const positive = (x: unknown, d: number) => (finite(x) && x > 0 ? x : d);
  return {
    cell: s.cell,
    for: s.for,
    step: finite(s.step) ? s.step : 0,
    ratio: positive(s.ratio, 1),
    low: positive(s.low, 0.6),
    high: positive(s.high, 1.7),
    label: s.label,
    ownData: s.ownData === true,
  };
}

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

// ---------------------------------------------------------------------------------------------
// Several models (B51)

export const MULTI_MIN_WINDOWS = 50; // the spec's floor per row
export const MULTI_MIN_MACS = 3; // ...and at least 3 Macs per window on average
const MULTI_COUNTS: MultiCount[] = ['all', '2', '3+'];
const MEMORY_CLASS = /^M\d{1,2}( (Pro|Max|Ultra))?\|\d+$/;

function readMultiRow(v: unknown): MultiRow | null {
  if (!v || typeof v !== 'object') return null;
  const r = v as Record<string, unknown>;
  if (typeof r.gemma !== 'boolean') return null;
  if (!MULTI_COUNTS.includes(r.count as MultiCount)) return null;
  if (!finite(r.windows) || r.windows < MULTI_MIN_WINDOWS) return null;
  if (!finite(r.macs) || r.macs < MULTI_MIN_MACS) return null;
  if (!finite(r.usdH) || r.usdH < 0) return null;
  if (!finite(r.paid) || r.paid < 0 || r.paid > 1) return null;
  const top = typeof r.topModel === 'string' && r.topModel ? r.topModel : null;
  const share =
    top &&
    finite(r.topModelShare) &&
    r.topModelShare > 0 &&
    r.topModelShare <= 1
      ? r.topModelShare
      : null;
  return {
    gemma: r.gemma,
    count: r.count as MultiCount,
    windows: r.windows,
    macs: r.macs,
    usdH: r.usdH,
    usdHMedian: finite(r.usdHMedian) && r.usdHMedian >= 0 ? r.usdHMedian : null,
    paid: r.paid,
    topModel: top,
    topModelShare: share,
    ...(isMethod(r.method) ? { method: r.method } : {}),
  };
}

/** The view's several-models part, read defensively: null when it is missing or malformed (an
 * older backend or file: nothing new shows). Bad rows are dropped, a repeated (Gemma, count)
 * keeps the first, and 2 / 3+ rows stay only in pairs, as the site publishes them. A row the
 * site still counts the older way ('legacy': Macs with none of their models loaded too) is
 * dropped: $ figures count only loaded Macs (Andrew, Oct 6). */
export function readViewMulti(v: unknown): NetworkViewMulti | null {
  if (!v || typeof v !== 'object') return null;
  const m = v as Record<string, unknown>;
  if (typeof m.cell !== 'string' || !MEMORY_CLASS.test(m.cell)) return null;
  if (!Array.isArray(m.rows)) return null;
  const kept = new Map<string, MultiRow>();
  for (const raw of m.rows) {
    const read = readMultiRow(raw);
    const r = read?.method === 'legacy' ? null : read;
    const key = r ? `${r.gemma}|${r.count}` : '';
    if (r && !kept.has(key)) kept.set(key, r);
  }
  for (const g of [false, true])
    if (!(kept.has(`${g}|2`) && kept.has(`${g}|3+`))) {
      kept.delete(`${g}|2`);
      kept.delete(`${g}|3+`);
    }
  const o = m.own as Record<string, unknown> | null | undefined;
  const own =
    o &&
    typeof o === 'object' &&
    Number.isInteger(o.models) &&
    (o.models as number) > 0 &&
    typeof o.gemma === 'boolean'
      ? { models: o.models as number, gemma: o.gemma }
      : null;
  const span =
    finite(m.since) && finite(m.until) && m.since < m.until
      ? { since: m.since, until: m.until }
      : { since: null, until: null };
  return { cell: m.cell, rows: [...kept.values()], own, ...span };
}

export const MULTI_FULL_DAYS = 7;
const shortDate = (at: number) =>
  new Date(at * 1000).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
  });

/** How long the rows stand on (since/until): 'in the last 7 days' once that covers 7 days, else
 * 'since Oct 2' (this Mac's local date); null when unknown, so the page says only 'N windows'. */
export function multiSpan(
  multi: Pick<NetworkViewMulti, 'since' | 'until'> | null | undefined,
  date: (at: number) => string = shortDate,
) {
  if (multi?.since == null || multi.until == null) return null;
  return multi.until - multi.since >= MULTI_FULL_DAYS * 86400
    ? `in the last ${MULTI_FULL_DAYS} days`
    : `since ${date(multi.since)}`;
}

/** The row for this Mac (the spec): its Gemma flag, and its model count's row (2, or 3 or more)
 * when the class has both, else the class's row for its Gemma flag; row null: none published.
 * null: nothing to show (no field, this Mac's set unknown, or one model). */
export function multiRowFor(multi: NetworkViewMulti | null | undefined): {
  cell: string;
  gemma: boolean;
  models: number;
  row: MultiRow | null;
} | null {
  const own = multi?.own;
  if (!multi || !own || own.models < 2) return null;
  const same = multi.rows.filter((r) => r.gemma === own.gemma);
  const split =
    same.some((r) => r.count === '2') && same.some((r) => r.count === '3+');
  const want: MultiCount = own.models === 2 ? '2' : '3+';
  const row =
    (split ? same.find((r) => r.count === want) : undefined) ??
    same.find((r) => r.count === 'all') ??
    null;
  return { cell: multi.cell, gemma: own.gemma, models: own.models, row };
}

/** '(without Gemma)', '(3 or more models, with Gemma)': the group a row stands for. */
export function multiGroup(row: Pick<MultiRow, 'gemma' | 'count'>) {
  const gemma = row.gemma ? 'with Gemma' : 'without Gemma';
  return row.count === '2'
    ? `2 models, ${gemma}`
    : row.count === '3+'
      ? `3 or more models, ${gemma}`
      : gemma;
}

/** The spec's line, Strategy Lab's wording (Oct 2): "Macs like yours running several models
 * (without Gemma): about $X/h, had paid work in Y% of 10-minute windows; mostly <model>". */
export function multiSummary(
  row: MultiRow,
  name: (id: string) => string,
  money: (usd: number) => string,
  span: string | null = null,
) {
  // A group that never earned (the site publishes usd_h 0, paid 0, no top model): say so
  // plainly instead of "about $0.00/h ... 0% of windows" (Strategy Lab, Oct 3).
  if (row.paid === 0)
    return `Macs like yours running several models (${multiGroup(row)}) had no paid work ${span ?? 'recently'}.`;
  const mostly = row.topModel ? `; mostly ${name(row.topModel)}` : '';
  return `Macs like yours running several models (${multiGroup(row)}): about ${money(row.usdH)}/h, had paid work in ${Math.round(row.paid * 100)}% of 10-minute windows${mostly}.`;
}

/** The detail under the line: whose figures, how many Macs over how many windows (and since
 * when: multiSpan), the median and the top model's share. */
export function multiDetail(
  cell: string,
  row: MultiRow,
  name: (id: string) => string,
  money: (usd: number) => string,
  span: string | null = null,
) {
  const many =
    row.count === '2'
      ? '2 models'
      : row.count === '3+'
        ? '3 or more models'
        : '2 or more models';
  const macs = row.macs.toLocaleString('en-US', { maximumFractionDigits: 1 });
  const parts = [
    `${classLabel(cell)} Macs offering ${many} ${row.gemma ? 'with' : 'without'} Gemma`,
    `about ${macs} Macs per 10-minute window, ${row.windows} windows${span ? ` ${span}` : ''}`,
  ];
  if (row.usdHMedian != null && row.paid > 0)
    parts.push(`median ${money(row.usdHMedian)}/h`);
  if (row.topModel && row.topModelShare != null)
    parts.push(
      `${name(row.topModel)} earned ${Math.round(row.topModelShare * 100)}% of their $`,
    );
  return parts.join(' · ');
}

/** No row for this Mac's group: one plain line. */
export const multiNone = (cell: string, gemma: boolean) =>
  `Not enough ${classLabel(cell)} Macs run several models ${gemma ? 'with' : 'without'} Gemma yet to show figures for them.`;

export const MULTI_GEMMA_LOWER = 0.9; // the Gemma row at least 10% lower (Strategy Lab, Oct 2)

/** The spec's Gemma caveat ("Gemma in the set lowers pay on most big classes"), with Strategy
 * Lab's guards (Oct 2): only for a Mac with Gemma in its set and a row of its own, and only when
 * its class has a Gemma and a no-Gemma row at the same count level (this Mac's row's level, else
 * both 'all') with the Gemma row at least 10% lower. Returns the level compared, or null. */
export function multiGemmaLower(
  multi: NetworkViewMulti | null | undefined,
): MultiCount | null {
  const pick = multiRowFor(multi);
  if (!multi || !pick?.gemma || !pick.row) return null;
  const levels: MultiCount[] =
    pick.row.count === 'all' ? ['all'] : [pick.row.count, 'all'];
  for (const level of levels) {
    const at = (g: boolean) =>
      multi.rows.find((r) => r.gemma === g && r.count === level);
    const yes = at(true),
      no = at(false);
    if (yes && no)
      return yes.usdH <= MULTI_GEMMA_LOWER * no.usdH ? level : null;
  }
  return null;
}

/** The Manual picker's pair line (Andrew, Oct 20: show the pair warning for every model): what Macs
 * like yours earned holding the ticked number of models, with or without Gemma, against Macs
 * running the pair row's top model alone, over the same days. The comparison only when that model
 * is at least half the row's pay and the class has its single-model figure; else the row's own
 * figure. null: fewer than two ticked, no data, or no row for this group. */
export function pairLine(
  view:
    | Pick<NetworkView, 'status' | 'start' | 'models' | 'multi'>
    | null
    | undefined,
  picks: readonly string[],
  name: (id: string) => string,
  money: (usd: number) => string,
): string | null {
  const multi = view?.multi;
  if (!view || view.status !== 'ok' || !multi || picks.length < 2) return null;
  const gemma = picks.some(isGemma);
  const count: MultiCount = picks.length === 2 ? '2' : '3+';
  const row =
    multi.rows.find((r) => r.gemma === gemma && r.count === count) ??
    multi.rows.find((r) => r.gemma === gemma && r.count === 'all');
  if (!row) return null;
  const span = multiSpan(multi);
  const label =
    row.count === '2'
      ? 'two models'
      : row.count === '3+'
        ? 'three or more models'
        : 'several models';
  const group = `${label} (${gemma ? 'with Gemma' : 'without Gemma'})`;
  if (row.paid === 0)
    return `Macs like yours running ${group} had no paid work ${span ?? 'recently'}.`;
  const alone = row.topModel
    ? view.models.find((m) => m.id === row.topModel && !m.standIn)
    : undefined;
  const base = alone
    ? meanUsd(
        view.start,
        alone.usdH,
        multi.since ?? -Infinity,
        multi.until ?? Infinity,
      )
    : null;
  const spanText = span ? ` ${span}` : '';
  if (
    base != null &&
    finite(base) &&
    base > 0 &&
    (row.topModelShare ?? 0) >= 0.5
  ) {
    const pct = Math.round(((row.usdH / base) * 100) / 5) * 5;
    return `Macs like yours running ${group} earned about ${pct}% as much per hour as Macs running ${name(row.topModel as string)} alone: ${money(row.usdH)}/h against ${money(base)}/h${spanText}.`;
  }
  return `Macs like yours running ${group} earned about ${money(row.usdH)}/h each${spanText}.`;
}

export const chipOf = (cls: string) => cls.slice(0, cls.lastIndexOf('|'));
/** 'M5 Pro|48' → 'M5 Pro 48 GB'; 'M5 Pro|all' → 'M5 Pro, any memory'. */
export function classLabel(cls: string | null | undefined) {
  if (!cls || !cls.includes('|')) return 'Macs like yours';
  const memory = cls.slice(cls.lastIndexOf('|') + 1);
  return memory === 'all'
    ? `${chipOf(cls)}, any memory`
    : `${chipOf(cls)} ${memory} GB`;
}
export const whyLabel: Record<string, string> = {
  memory: 'needs more memory than this Mac has',
  size: 'too big for this Mac’s memory',
  load: 'this Mac never has enough free memory to load it',
  capabilities: 'needs an M5 chip',
};
export const isGemma = (model: string) => /^gemma/i.test(model);

// ---------------------------------------------------------------------------------------------
// Validation

const series = (v: unknown, n: number) =>
  Array.isArray(v) && v.length === n && v.every((x) => x === null || finite(x));
const nullableNumber = (v: unknown) =>
  v === null || v === undefined || finite(v);

export function validNetworkView(v: unknown): v is NetworkView {
  if (!v || typeof v !== 'object') return false;
  const d = v as NetworkView;
  if (
    !['ok', 'waiting', 'no-class'].includes(d.status) ||
    !finite(d.at) ||
    !finite(d.start) ||
    !Number.isInteger(d.hours) ||
    d.hours < 1 ||
    d.hours > 24 * 31 ||
    !d.hosted ||
    typeof d.hosted !== 'object' ||
    typeof d.hosted.ready !== 'boolean' ||
    !d.local ||
    typeof d.local.used !== 'boolean' ||
    typeof d.catalog !== 'boolean' ||
    !Array.isArray(d.models)
  )
    return false;
  return d.models.every((m) => {
    if (!m || typeof m.id !== 'string' || typeof m.fits !== 'boolean')
      return false;
    if (!m.fits) return true;
    return (
      (
        [
          'macs',
          'reqH',
          'reqMed',
          'zero',
          'usdH',
          'usdNext',
          'pressure',
          'warm',
        ] as const
      ).every((k) => series(m[k], d.hours)) &&
      typeof m.priced === 'boolean' &&
      nullableNumber(m.pressureNow) &&
      Array.isArray(m.own) &&
      m.own.every(
        (r) => Array.isArray(r) && r.length === 3 && r.every((x) => finite(x)),
      )
    );
  });
}

/** The view's loaded-only part, read defensively (an older backend or file has none: null).
 * Shares outside 0-1 or for a malformed class are left out. */
export function readViewLoaded(v: unknown): NetworkViewLoaded | null {
  if (!v || typeof v !== 'object') return null;
  const l = v as Record<string, unknown>;
  const share: Record<string, number> = {};
  const raw = l.share;
  if (raw && typeof raw === 'object' && !Array.isArray(raw))
    for (const [cls, x] of Object.entries(raw as Record<string, unknown>))
      if (/^M\d{1,2}( (Pro|Max|Ultra))?\|(\d+|all)$/.test(cls) && finite(x))
        if (x >= 0 && x <= 1) share[cls] = x;
  return { firstHour: finite(l.firstHour) ? l.firstHour : null, share };
}

/** A model's per-slot method and loaded Macs, read defensively: a list that isn't `hours` long
 * is dropped (no label), an unknown value reads null. Never rejects the view. Its $ series count
 * only Macs with the model loaded (loadedPay). */
export function readModelLoaded(
  m: NetworkViewModel,
  hours: number,
): NetworkViewModel {
  const { method, loadedMacs, ...rest } = m;
  const out: NetworkViewModel = rest;
  if (Array.isArray(method) && method.length === hours)
    out.method = method.map((x) => (isMethod(x) ? x : null));
  if (Array.isArray(loadedMacs) && loadedMacs.length === hours)
    out.loadedMacs = loadedMacs.map((x) => (finite(x) && x >= 0 ? x : null));
  return loadedPay(out);
}

/** Earnings figures count only Macs with the model loaded (Andrew, Oct 3; Oct 6): the model's $
 * series (usdH, usdNext) with the hours the site still counted the older way ('legacy': Macs
 * offering it without it loaded too) left empty, so no 7-day average, demand bin, typical day or
 * estimate reads them. Requests and demand are left as they are; hours of unknown method (an
 * older file) too. Same model back when nothing changes. */
export function loadedPay(m: NetworkViewModel): NetworkViewModel {
  const method = m.method;
  if (!method?.includes('legacy')) return m;
  const keep = (s: Series | undefined) =>
    s && s.map((v, i) => (method[i] === 'legacy' ? null : v));
  return { ...m, usdH: keep(m.usdH), usdNext: keep(m.usdNext) };
}

// ---------------------------------------------------------------------------------------------
// Loaded Macs only (Andrew, Oct 3)

export type MethodMix = { loaded: number; legacy: number };
/** How the hours with a figure (`values`, default $/h, else requests) in [from, to) were counted;
 * hours of unknown method are not counted. */
export function methodMix(
  model: NetworkViewModel,
  from = -Infinity,
  to = Infinity,
  start = 0,
  values: Series | undefined = model.priced ? model.usdH : model.reqH,
): MethodMix {
  const mix = { loaded: 0, legacy: 0 };
  (model.method ?? []).forEach((m, i) => {
    const at = start + i * 3600,
      v = values?.[i];
    if (m && at >= from && at < to && v != null && finite(v)) mix[m] += 1;
  });
  return mix;
}

/** The short source note for figures over these hours: from Macs with the model loaded, the older
 * figures that also counted Macs without it, or how many hours are which. null: nothing known (an
 * older file), so no note. */
export function methodNote(mix: MethodMix | null | undefined) {
  if (!mix || mix.loaded + mix.legacy === 0) return null;
  if (!mix.legacy) return caveats.loaded;
  if (!mix.loaded) return caveats.legacy;
  return caveats.mixed(mix.loaded, mix.loaded + mix.legacy);
}

/** One method for a set of hours: 'mixed' when they differ; null when none is known. */
export const mixMethod = (mix: MethodMix): Method | 'mixed' | null =>
  mix.loaded && mix.legacy
    ? 'mixed'
    : mix.loaded
      ? 'loaded'
      : mix.legacy
        ? 'legacy'
        : null;

/** The class's loaded share (the site's loaded_share: of the Mac time of Macs offering models in
 * this class, the share that had a model loaded and could serve), or null when unknown. */
export function loadedShareFor(
  view: Pick<NetworkView, 'loaded'> | null | undefined,
  cls: string | null | undefined,
): number | null {
  const x = cls ? view?.loaded?.share?.[cls] : undefined;
  return finite(x) && x >= 0 && x <= 1 ? x : null;
}

/** A "switch to model X pays $Y" figure counts only Macs with X loaded; a Mac of the class is
 * loaded and able to serve only `share` of its time, so what switching can be expected to pay is
 * usd x share (native/network_view.discount_by_loaded_share). null when either is unknown: the
 * caller decides, never a silent full figure. */
export function discountByLoadedShare(
  usd: number | null | undefined,
  share: number | null | undefined,
): number | null {
  if (!finite(usd) || usd < 0 || !finite(share) || share < 0 || share > 1)
    return null;
  return usd * share;
}

/** How the hours behind the page's 7-day figures for a model were counted. */
export const weekMix = (view: NetworkView, model: NetworkViewModel) =>
  methodMix(
    model,
    hourStart(view.at) - TYPICAL_DAYS * 86400,
    Infinity,
    view.start,
  );

/** BloomGauge's own hours (in the last day) a model needs, all with no other Mac having it
 * loaded, before the page says none do. */
export const NONE_LOADED_MIN_HOURS = 3;
/** The class whose figures a model shows: a stand-in's, its chip at any memory, or this Mac's. */
export const figuresClass = (view: NetworkView, model: NetworkViewModel) =>
  model.standIn ? (view.standIn?.cell ?? null) : (model.cls ?? view.cell);
/** This Mac serves the model now (view.currentModel or currentModels). */
export const onThisMac = (view: NetworkView, id: string) =>
  id === view.currentModel ||
  (Array.isArray(view.currentModels) && view.currentModels.includes(id));
/** No Macs of the class a model's figures are for have it loaded, so its $ figures would be $0
 * from Macs that only offer it: the site's loaded share for that class is 0, or in BloomGauge's
 * own readings of the last 24 hours at least NONE_LOADED_MIN_HOURS published hours had no other
 * Mac with it loaded, and no hour then counted as loaded. Never for a model this Mac serves now
 * (its own figures leave it out, so "none" would be wrong): it shows the figures as usual. */
export function noLoadedMacs(
  view: NetworkView,
  model: NetworkViewModel,
): boolean {
  if (!model.fits || onThisMac(view, model.id)) return false;
  if (loadedShareFor(view, figuresClass(view, model)) === 0) return true;
  const from = hourStart(view.at) - 23 * 3600;
  let none = 0;
  for (let i = 0; i < view.hours; i++) {
    const at = view.start + i * 3600;
    if (at < from || model.macs?.[i] == null) continue;
    if (model.method?.[i] === 'loaded') return false;
    const n = model.loadedMacs?.[i];
    if (n == null || !finite(n)) continue;
    if (n > 0) return false;
    none += 1;
  }
  return none >= NONE_LOADED_MIN_HOURS;
}

// ---------------------------------------------------------------------------------------------
// Small statistics

/** The p-quantile of sorted values, linear between ranks (R type 7). */
export function quantile(sorted: number[], p: number): number | null {
  if (!sorted.length) return null;
  const at = (sorted.length - 1) * p,
    lo = Math.floor(at),
    hi = Math.ceil(at);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (at - lo);
}
export const median = (xs: number[]) =>
  quantile(
    [...xs].sort((a, b) => a - b),
    0.5,
  );
const mean = (xs: number[]) =>
  xs.length ? xs.reduce((s, x) => s + x, 0) / xs.length : null;

export type HourOf = (at: number) => number;
/** Hour of day in this Mac's time zone (all times are shown in local time). */
export const localHour: HourOf = (at) => new Date(at * 1000).getHours();

const hourStart = (t: number) => Math.floor(t / 3600) * 3600;

/** (slot time, value) for the slots with a value, start <= at < end. */
function points(
  start: number,
  values: Series | undefined,
  from = -Infinity,
  to = Infinity,
) {
  const out: { at: number; value: number }[] = [];
  (values ?? []).forEach((value, i) => {
    const at = start + i * 3600;
    if (value !== null && finite(value) && at >= from && at < to)
      out.push({ at, value });
  });
  return out;
}

/** The complete hours of the last `days` days before now's hour. */
const pastWindow = (now: number, days: number) =>
  [hourStart(now) - days * 86400, hourStart(now)] as const;

/** "Oct 25": the day an average that the pay epoch cut short begins (the viewer's local day). */
export const sinceDay = (at: number) =>
  new Date(at * 1000).toLocaleDateString([], {
    month: 'short',
    day: 'numeric',
  });

/** The start of an average over the last `days` days: the window's, or the first whole hour after
 * `since` (the view's payEpoch) when that is later, with `from` the hour it truly starts at and
 * `since` set only when it cut the window short (the page then says "since Oct 25"). */
function averageFrom(now: number, days: number, since?: number | null) {
  const [from] = pastWindow(now, days);
  const cut = finite(since) ? Math.ceil(since / 3600) * 3600 : -Infinity;
  return cut > from
    ? { from: cut, since: cut }
    : { from, since: null as number | null };
}

// ---------------------------------------------------------------------------------------------
// Metrics 1 and 4: last 24 hours and the typical day

export type TypicalHour = {
  hour: number;
  median: number | null;
  q1: number | null;
  q3: number | null;
  n: number;
};

/** By hour of day (local), the median and interquartile range of the last `days` days'
 * complete hours (from `since`, the view's payEpoch, when that is later: no band until
 * TYPICAL_MIN_DAYS days stand on the new pay); an hour of day needs TYPICAL_MIN_DAYS values. */
export function typicalDay(
  start: number,
  values: Series | undefined,
  now: number,
  hourOf: HourOf = localHour,
  days = TYPICAL_DAYS,
  since?: number | null,
): TypicalHour[] {
  const to = pastWindow(now, days)[1];
  const { from } = averageFrom(now, days, since);
  const by: number[][] = Array.from({ length: 24 }, () => []);
  for (const p of points(start, values, from, to))
    by[hourOf(p.at)].push(p.value);
  return by.map((xs, hour) => {
    const s = [...xs].sort((a, b) => a - b),
      ok = s.length >= TYPICAL_MIN_DAYS;
    return {
      hour,
      median: ok ? quantile(s, 0.5) : null,
      q1: ok ? quantile(s, 0.25) : null,
      q3: ok ? quantile(s, 0.75) : null,
      n: s.length,
    };
  });
}

/** The last 24 slots (through the current hour), with the typical-day band for each. */
export function lastDay(
  start: number,
  values: Series | undefined,
  now: number,
  hourOf: HourOf = localHour,
  since?: number | null,
) {
  const typical = typicalDay(start, values, now, hourOf, TYPICAL_DAYS, since);
  const end = hourStart(now) + 3600;
  return Array.from({ length: 24 }, (_, i) => {
    const at = end - (24 - i) * 3600,
      slot = (at - start) / 3600,
      t = typical[hourOf(at)];
    const value =
      Number.isInteger(slot) && slot >= 0 ? (values?.[slot] ?? null) : null;
    return {
      at,
      value,
      median: t.median,
      band:
        t.q1 !== null && t.q3 !== null
          ? ([t.q1, t.q3] as [number, number])
          : null,
    };
  });
}

/** A line for the last-24-hours chart when the pay epoch leaves hours without a typical-day
 * band (Andrew, Oct 27: the band looked missing): when it fills in, or null when every hour has
 * one or the epoch did not cut the window. */
export function typicalNote(
  day: { band: [number, number] | null }[],
  now: number,
  since?: number | null,
) {
  const { since: cut } = averageFrom(now, TYPICAL_DAYS, since);
  if (cut === null || day.every((d) => d.band)) return null;
  const ready = cut + TYPICAL_MIN_DAYS * 86400;
  return now < ready
    ? `Typical day fills in by ${sinceDay(ready)}: it uses only pay since ${sinceDay(cut)}.`
    : `Typical day needs ${TYPICAL_MIN_DAYS} days of pay for each hour since ${sinceDay(cut)}.`;
}

/** The latest value within RECENT_SECONDS of now, and its hour. */
export function latest(start: number, values: Series | undefined, now: number) {
  const recent = points(
    start,
    values,
    hourStart(now) - RECENT_SECONDS,
    Infinity,
  );
  const last = recent[recent.length - 1];
  return last ? { value: last.value, at: last.at } : { value: null, at: null };
}

// ---------------------------------------------------------------------------------------------
// Metric 2: share of Macs with zero requests

export function zeroShare(
  start: number,
  zero: Series | undefined,
  now: number,
  days = TYPICAL_DAYS,
  since?: number | null,
) {
  const w = averageFrom(now, days, since);
  const hours = points(start, zero, w.from, Infinity);
  const last = latest(start, zero, now);
  return {
    last: last.value,
    lastAt: last.at,
    average: mean(hours.map((p) => p.value)),
    hours: hours.length,
    since: w.since,
  };
}

// ---------------------------------------------------------------------------------------------
// Metric 3: competition

export function competition(
  model: NetworkViewModel,
  start: number,
  now: number,
) {
  return {
    classMacs: latest(start, model.macs, now).value,
    networkWarm: latest(start, model.warm, now).value,
  };
}

// ---------------------------------------------------------------------------------------------
// Metric 4: estimated $/h per Mac at list price (and if one more Mac joined)

export function payEstimate(
  model: NetworkViewModel,
  start: number,
  now: number,
  days = TYPICAL_DAYS,
  since?: number | null,
) {
  if (!model.priced)
    return {
      last: null,
      lastAt: null,
      average: null,
      averageNext: null,
      hours: 0,
      since: null as number | null,
    };
  const w = averageFrom(now, days, since);
  const usd = points(start, model.usdH, w.from, Infinity);
  const next = points(start, model.usdNext, w.from, Infinity);
  const last = latest(start, model.usdH, now);
  return {
    last: last.value,
    lastAt: last.at,
    average: mean(usd.map((p) => p.value)),
    averageNext: mean(next.map((p) => p.value)),
    hours: usd.length,
    since: w.since,
  };
}

/** Mean $/h over the published hours with from <= at < to (the spec's metric-4 check). */
export function meanUsd(
  start: number,
  usdH: Series | undefined,
  from = -Infinity,
  to = Infinity,
) {
  return mean(points(start, usdH, from, to).map((p) => p.value));
}

// ---------------------------------------------------------------------------------------------
// Metric 5: pay vs demand

export type DemandBin = {
  low: number;
  high: number | null;
  label: string;
  usd: number;
  hours: number;
};
const binLabel = (low: number, high: number | null) =>
  high === null ? `${low}+` : `${low}–${high}`;

/** Metric 4 grouped by the model's network demand that hour; only bins with >= minHours
 * class-hours (hours with both a $ estimate and a demand reading). */
export function payByDemand(
  model: NetworkViewModel,
  minHours = MIN_BIN_HOURS,
): DemandBin[] {
  if (!model.priced) return [];
  const sums = DEMAND_BINS.map(() => [0, 0]);
  (model.usdH ?? []).forEach((usd, i) => {
    const p = model.pressure?.[i];
    if (
      usd === null ||
      !finite(usd) ||
      p === null ||
      p === undefined ||
      !finite(p) ||
      p < 0
    )
      return;
    const b = DEMAND_BINS.findIndex(
      ([lo, hi]) => p >= lo && (hi === null || p < hi),
    );
    sums[b][0] += usd;
    sums[b][1] += 1;
  });
  return DEMAND_BINS.flatMap(([low, high], i) =>
    sums[i][1] >= minHours
      ? [
          {
            low,
            high,
            label: binLabel(low, high),
            usd: sums[i][0] / sums[i][1],
            hours: sums[i][1],
          },
        ]
      : [],
  );
}

// ---------------------------------------------------------------------------------------------
// Metric 6: network demand now, and the usual level for this hour

export function demandNow(
  model: NetworkViewModel,
  start: number,
  now: number,
  hourOf: HourOf = localHour,
  days = TYPICAL_DAYS,
  since?: number | null,
) {
  const to = pastWindow(now, days)[1];
  const { from } = averageFrom(now, days, since);
  const same = points(start, model.pressure, from, to).filter(
    (p) => hourOf(p.at) === hourOf(now),
  );
  const usual =
    same.length >= TYPICAL_MIN_DAYS ? median(same.map((p) => p.value)) : null;
  const current = finite(model.pressureNow) ? model.pressureNow : null;
  return {
    now: current,
    usual,
    days: same.length,
    spike:
      current !== null &&
      usual !== null &&
      current > 0 &&
      current >= SPIKE_RATIO * usual,
  };
}

// ---------------------------------------------------------------------------------------------
// Metric 7: how this Mac compares (local only)

/** This Mac's paid $ per ready hour ÷ the class estimate for the same hours: hours with >=
 * OWN_MIN_SECONDS ready and a class estimate; shown from OWN_MIN_HOURS such hours.
 *
 * Only B33 hours (`local` 1) count: there the class estimate is the other Macs', this Mac left
 * out. The file's hours include this Mac, which with 3–5 Macs in a class pulls the ratio toward
 * 1, so they are never used here (Strategy Lab and BK Main, Oct 1). */
export function macCompare(
  model: NetworkViewModel,
  start: number,
  minSeconds = OWN_MIN_SECONDS,
  minHours = OWN_MIN_HOURS,
) {
  if (!model.priced || !model.own?.length) return null;
  let usd = 0,
    estimate = 0,
    seconds = 0,
    hours = 0;
  for (const [hour, paid, ready] of model.own) {
    const slot = (hour - start) / 3600;
    const ours = Number.isInteger(slot) && model.local?.[slot] === 1;
    const cls = ours ? model.usdH?.[slot] : null;
    if (ready < minSeconds || cls === null || cls === undefined || !finite(cls))
      continue;
    usd += paid;
    estimate += (cls * ready) / 3600;
    seconds += ready;
    hours += 1;
  }
  if (hours < minHours || estimate <= 0) return null;
  return { ratio: usd / estimate, hours, readyHours: seconds / 3600 };
}

export const ratioLabel = (r: number) =>
  `${r >= 10 ? Math.round(r) : r.toFixed(1)}×`;

// ---------------------------------------------------------------------------------------------
// Demand & earnings on a new install: the network's points for Macs like yours

export type NetworkPoint = { at: number; pressure: number; value: number };
/** (demand, outcome) per published hour, for the empty Demand & earnings chart. Only
 * outcomes the file has: $/h (estimate at list price) and requests/minute per Mac. */
export function networkPoints(
  model: NetworkViewModel | undefined,
  start: number,
  metric: string,
): NetworkPoint[] {
  if (!model?.fits) return [];
  const values =
    metric === 'usdPerHour'
      ? model.priced
        ? model.usdH
        : undefined
      : metric === 'requestsPerMinute'
        ? model.reqH?.map((r) => (r === null ? null : r / 60))
        : undefined;
  if (!values) return [];
  const out: NetworkPoint[] = [];
  values.forEach((value, i) => {
    const pressure = model.pressure?.[i];
    if (value !== null && finite(value) && pressure != null && finite(pressure))
      out.push({ at: start + i * 3600, pressure, value });
  });
  return out;
}

/** The models in the order shown: this Mac's model first, then by name; models that don't fit
 * last. Never by pay: this view is information, not a ranking. */
export function orderModels(
  models: NetworkViewModel[],
  current: string | null,
  label: (id: string) => string,
) {
  return [...models].sort(
    (a, b) =>
      Number(b.fits) - Number(a.fits) ||
      Number(b.id === current) - Number(a.id === current) ||
      label(a.id).localeCompare(label(b.id)),
  );
}
