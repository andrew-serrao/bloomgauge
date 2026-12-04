/**
 * Network demand (Analysis > Network, Andrew Oct 20): demand across Darkbloom, one row of bars per
 * model, each on its own scale, with all models together on top (Andrew Oct 22: "the large time
 * period bars aren't very informative"). Read from GET /api/network/supply-demand
 * (native/network_supply_demand.py, 1.64), which saves Darkbloom's public models file: every request
 * by model with its tokens, from Oct 22 23:54Z. In requests, the hours before it began come from
 * the older model-demand file, which missed most Gemma 4 26B and GPT-OSS 20B requests, so a dashed
 * line marks where the two meet on the rows it changes. The All models row is the whole network
 * (every request, private ones too) from the totals this Mac saved since it first ran, which reach
 * back before both files (Andrew Oct 23: request volume as far back as possible). Each model's last day as Darkbloom
 * labels it rides along (`facts`). Pure functions: the card (components/dashboard/network-demand.tsx
 * and network-demand-bars.tsx) draws them.
 */

export type DemandRange = '24h' | '7d' | '30d' | 'all';
export const DEMAND_RANGES: readonly { value: DemandRange; label: string }[] = [
  { value: '24h', label: '24 hours' },
  { value: '7d', label: '7 days' },
  { value: '30d', label: '30 days' },
  { value: 'all', label: 'All time' },
];

export type DemandMeasure = 'tokens' | 'requests';
export const DEMAND_MEASURES: readonly {
  value: DemandMeasure;
  label: string;
}[] = [
  { value: 'tokens', label: 'Tokens' },
  { value: 'requests', label: 'Requests' },
];

export type DemandBucket = {
  from: number;
  to: number;
  values: Record<string, number>;
  partial: boolean;
};
export type WeekChange = {
  last: number;
  before: number;
  models: Record<
    string,
    { last: number; before: number; change: number | null }
  >;
};
/** What one bar spans: an hour, a local 6-hour slot (the last 7 days), a local day, a local week. */
export type DemandUnit = 'hour' | '6h' | 'day' | 'week';
/** In requests: where the older file's hours end, and the rows whose hours there are not
 * comparable (the models it under- or over-counts, and all models together). */
export type OlderFile = { until: number; models: string[]; all: boolean };
export type DemandLabel =
  | 'needs_machines'
  | 'balanced'
  | 'crowded'
  | 'insufficient_data';
export type TurnAway =
  | 'no_free_machine'
  | 'too_slow'
  | 'timed_out'
  | 'too_large'
  | 'coordinator';
/** A model's last 24 hours as Darkbloom published them (network_supply_demand.summary). */
export type ModelFacts = {
  label: DemandLabel | null;
  requests: number | null;
  /** Shares of requests and of machines, 0 to 1. */
  turnedAway: number | null;
  reason: TurnAway | null;
  machines: number | null;
  busy: number | null;
  /** Tokens per served request. */
  prompt: number | null;
  completion: number | null;
  /** Completion tokens per served request before the last day (1.64): null until saved. */
  completionUsual: number | null;
  /** On Macs like this one, while the model is in a small-request wave there (1.64,
   * native/wave_check.py): completion tokens a request lately and before. */
  classWave: { completion: number; usual: number } | null;
  /** In how many of its last published hours Darkbloom's needs-machines rule held. */
  short: { hours: number; of: number };
};
export type DemandFacts = { models: Record<string, ModelFacts> };
/** The whole network, bar by bar (the buckets' order): every request, private ones too, from the
 * series this Mac saved; null where its hours are mostly not saved. `week` is the last 7 days
 * against the 7 before, null until both are saved. */
export type NetworkTotals = {
  values: (number | null)[];
  start: number;
  week: { last: number; before: number } | null;
};
export type NetworkDemand = {
  range: DemandRange;
  measure: DemandMeasure;
  unit: DemandUnit;
  models: string[];
  buckets: DemandBucket[];
  coverageStart: number | null;
  coverageEnd: number | null;
  week: WeekChange | null;
  older: OlderFile | null;
  /** The hour the per-model readings begin (this file's, or the older one's in requests). */
  modelsStart: number | null;
  totals: NetworkTotals | null;
  facts: DemandFacts | null;
};

/** The model rows named on the card; the rest are one "Other models" row. */
export const NAMED_MODELS = 6;
export const OTHER = 'other';
/** The first row: every model together. */
export const ALL = 'all';
/** A model needs this much across both weeks to be "the biggest move". */
export const MOVE_MIN: Record<DemandMeasure, number> = {
  requests: 20000,
  tokens: 20_000_000,
};
/** Other's week change needs this much in the week before, as each model's does in the collector. */
export const CHANGE_MIN: Record<DemandMeasure, number> = {
  requests: 500,
  tokens: 1_000_000,
};
/** Within this share of the week before, the week is "steady". */
export const STEADY = 0.03;

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

const share = (v: unknown) => finite(v) && v >= 0 && v <= 1;
const orNull = (v: unknown) => (finite(v) && v >= 0 ? v : null);
const LABEL_IDS: readonly string[] = [
  'needs_machines',
  'balanced',
  'crowded',
  'insufficient_data',
];
const REASON_IDS: readonly string[] = [
  'no_free_machine',
  'too_slow',
  'timed_out',
  'too_large',
  'coordinator',
];

/** One model's facts with each odd field left out (null); null when it isn't an object. Also
 * read by the Manager's per-model checks and Why not earning? (1.64). */
export function readModelFacts(value: unknown): ModelFacts | null {
  if (!value || typeof value !== 'object') return null;
  const f = value as ModelFacts;
  const short = f.short;
  return {
    label: LABEL_IDS.includes(f.label as string) ? f.label : null,
    requests: orNull(f.requests),
    turnedAway: share(f.turnedAway) ? f.turnedAway : null,
    reason: REASON_IDS.includes(f.reason as string) ? f.reason : null,
    machines: orNull(f.machines),
    busy: share(f.busy) ? f.busy : null,
    prompt: orNull(f.prompt),
    completion: orNull(f.completion),
    completionUsual: orNull(f.completionUsual),
    classWave:
      f.classWave &&
      orNull(f.classWave.completion) !== null &&
      orNull(f.classWave.usual) !== null
        ? { completion: f.classWave.completion, usual: f.classWave.usual }
        : null,
    short:
      short && finite(short.hours) && finite(short.of)
        ? { hours: short.hours, of: short.of }
        : { hours: 0, of: 0 },
  };
}

/** GET /api/network/model-facts: each model's last day (also under a Mac's own ids), as far as
 * it is whole. An older backend, a stale reading or a bad answer gives {}: a readout then simply
 * shows no label. */
export function readFactsFile(value: unknown): Record<string, ModelFacts> {
  const models = (value as { models?: unknown } | null)?.models;
  if (!models || typeof models !== 'object') return {};
  const out: Record<string, ModelFacts> = {};
  for (const [id, f] of Object.entries(models)) {
    const read = readModelFacts(f);
    if (read) out[id] = read;
  }
  return out;
}

const FEED_IDS: Record<string, string> = {
  'gemma-4-26b-qat-4bit': 'gemma-4-26b',
};
const BUILD_WORD = /-(?:qat|mlx|mtp|mopd|fp8|fp16|bf16|mxfp4|mxfp8|[2-8]bit)$/;
const bare = (id: string) => (id.split('/').pop() ?? id).toLowerCase();
const plain = (id: string) => {
  let out = bare(id);
  for (;;) {
    const cut = out.replace(BUILD_WORD, '');
    if (cut === out || !cut) return out;
    out = cut;
  }
};

/** A Mac's model id in the facts file's words (mirrors native feed_id): the same id, the known
 * alias, the same id in another case or without its owner prefix, then without trailing build
 * words (gpt-oss-20b-mxfp4 is gpt-oss-20b). Each step only when it picks one id, so Gemma's
 * separate 8-bit model is never read as the base one. */
export function factsFor(
  facts: Record<string, ModelFacts>,
  model: string,
): ModelFacts | undefined {
  if (facts[model]) return facts[model];
  const ids = Object.keys(facts);
  const alias = FEED_IDS[model];
  if (alias && facts[alias]) return facts[alias];
  for (const key of [bare, plain]) {
    const found = ids.filter((i) => key(i) === key(model));
    if (found.length === 1) return facts[found[0]];
  }
  return undefined;
}

/** Each model's facts as far as they are whole; a model sent wrong is left out, never the card. */
function readFacts(d: unknown): DemandFacts | null {
  const models = (d as DemandFacts | null)?.models;
  if (!models || typeof models !== 'object') return null;
  const out: Record<string, ModelFacts> = {};
  for (const [id, f] of Object.entries(models)) {
    const read = readModelFacts(f);
    if (read) out[id] = read;
  }
  return { models: out };
}

/** The report as the collector sends it, or an Error naming what is wrong. */
export function readNetworkDemand(d: unknown): NetworkDemand {
  const r = d as NetworkDemand;
  if (
    !r ||
    typeof r !== 'object' ||
    !['hour', '6h', 'day', 'week'].includes(r.unit) ||
    !['tokens', 'requests'].includes(r.measure) ||
    !Array.isArray(r.models) ||
    !r.models.every((m) => typeof m === 'string') ||
    !Array.isArray(r.buckets) ||
    !r.buckets.every(
      (b) =>
        b &&
        finite(b.from) &&
        finite(b.to) &&
        b.to > b.from &&
        b.values &&
        typeof b.values === 'object' &&
        Object.values(b.values).every((v) => finite(v) && v >= 0),
    )
  )
    throw Error('Incomplete network demand response.');
  if (r.week !== null && r.week !== undefined) {
    const w = r.week;
    if (!finite(w.last) || !finite(w.before) || typeof w.models !== 'object')
      throw Error('Incomplete network demand response.');
  }
  // without it, bars from the two files would read as one series
  if (
    r.older !== null &&
    r.older !== undefined &&
    (!finite(r.older.until) ||
      !Array.isArray(r.older.models) ||
      typeof r.older.all !== 'boolean')
  )
    throw Error('Incomplete network demand response.');
  return {
    ...r,
    week: r.week ?? null,
    older: r.older ?? null,
    modelsStart: finite(r.modelsStart) ? r.modelsStart : null,
    totals: readTotals(r.totals, r.buckets.length),
    facts: readFacts(r.facts),
  };
}

/** The totals when they are whole (one value per bucket); a bad answer leaves them out, never the
 * card, which then adds its rows up as before. */
function readTotals(value: unknown, buckets: number): NetworkTotals | null {
  const t = value as NetworkTotals | null | undefined;
  if (
    !t ||
    typeof t !== 'object' ||
    !finite(t.start) ||
    !Array.isArray(t.values) ||
    t.values.length !== buckets ||
    !t.values.every((v) => v === null || (finite(v) && v >= 0))
  )
    return null;
  const w = t.week;
  return {
    values: t.values,
    start: t.start,
    week:
      w && finite(w.last) && finite(w.before) && w.before > 0
        ? { last: w.last, before: w.before }
        : null,
  };
}

/** The week change of the whole network, as a WeekChange with no models: null without both weeks. */
export function totalsWeek(totals: NetworkTotals | null): WeekChange | null {
  return totals?.week ? { ...totals.week, models: {} } : null;
}

export type DemandSeries = { id: string; label: string; color: string };
export type DemandRow = { from: number; to: number; values: (number | null)[] };

/** Top models in the range (colour follows the model), the rest as Other. */
export function demandSeries(
  data: NetworkDemand,
  label: (id: string) => string,
  color: (id: string) => string,
  otherColor: string,
  named = NAMED_MODELS,
) {
  const top = data.models.slice(0, named);
  const rest = data.models.slice(named);
  const series: DemandSeries[] = top.map((id) => ({
    id,
    label: label(id),
    color: color(id),
  }));
  if (rest.length)
    series.push({ id: OTHER, label: 'Other models', color: otherColor });
  const sum = (b: DemandBucket, ids: string[]) =>
    ids.reduce((n, id) => n + (b.values[id] ?? 0), 0);
  const rows: DemandRow[] = data.buckets.map((b) => {
    const known = Object.keys(b.values).length > 0;
    // a bucket nothing was recorded in stays unknown (the chart's gap strip), never zero
    return {
      from: b.from,
      to: b.to,
      values: series.map((s) =>
        known ? (s.id === OTHER ? sum(b, rest) : (b.values[s.id] ?? 0)) : null,
      ),
    };
  });
  return { series, rows, top, rest };
}

/** The report without the days before anything was saved (30 days on a Mac that has run 26): a row
 * starts where its data does. Hourly readings keep their 24 hours, a gap shown as a gap. */
export function trimEmptyStart(data: NetworkDemand): NetworkDemand {
  if (data.unit === 'hour') return data;
  const first = data.buckets.findIndex(
    (b, i) =>
      Object.keys(b.values).length > 0 || data.totals?.values[i] != null,
  );
  return first > 0
    ? {
        ...data,
        buckets: data.buckets.slice(first),
        totals: data.totals && {
          ...data.totals,
          values: data.totals.values.slice(first),
        },
      }
    : data;
}

/** One row of bars: a value per bucket, null where nothing was recorded. */
export type DemandLine = DemandSeries & { values: (number | null)[] };

/** The rows of the card: all models together (the whole network's totals where saved), then each
 * model (Other sums the rest). */
export function demandLines(
  series: DemandSeries[],
  rows: DemandRow[],
  all: DemandSeries,
  totals: (number | null)[] | null = null,
): DemandLine[] {
  return [
    {
      ...all,
      // the whole network where the Mac saved it, else the rows added up
      values: rows.map((r, i) =>
        totals?.[i] != null
          ? totals[i]
          : r.values.every((v) => v === null)
            ? null
            : r.values.reduce<number>((n, v) => n + (v ?? 0), 0),
      ),
    },
    ...series.map((s, k) => ({
      ...s,
      values: rows.map((r) => r.values[k] ?? null),
    })),
  ];
}

/** A row's demand for the bar picked, or for the whole period; null for a bar with no reading. */
export function lineTotal(
  values: (number | null)[],
  picked: number | null,
): number | null {
  if (picked !== null) return values[picked] ?? null;
  return values.reduce<number>((n, v) => n + (v ?? 0), 0);
}

/** The tallest bar of a row (at least 1, so an empty row still has a scale). */
export const peakOf = (values: (number | null)[]): number =>
  Math.max(1, ...values.map((v) => v ?? 0));

/** A round step with at most 5 gaps up to `max`: 1, 2, 2.5 or 5 times a power of ten. */
export function niceStep(max: number): number {
  for (let p = 1; p < 1e12; p *= 10)
    for (const s of [1, 2, 2.5, 5]) if (max / (s * p) <= 5) return s * p;
  return max;
}

/** An enlarged row's value axis: a round top just over its tallest bar, ticks up from zero. */
export function barAxis(peak: number): { top: number; ticks: number[] } {
  const over = Math.max(1, peak) * 1.04;
  const step = niceStep(over);
  const top = Math.ceil(over / step) * step;
  const ticks: number[] = [];
  for (let i = 0; i * step <= top + step / 2; i++) ticks.push(i * step);
  return { top, ticks };
}

/** A label under an enlarged row's bars. */
export type AxisMark = {
  /** Where it sits, in bars from the left edge (the middle of a bar is index + 0.5). */
  at: number;
  /** The bar whose time it names. */
  index: number;
  align: 'start' | 'middle' | 'end';
  /** hour "6 AM", weekday "Fri", weekday-date "Fri 16", date "Oct 16". */
  text: 'hour' | 'weekday' | 'weekday-date' | 'date';
};
/** How wide each label is at the chart's 10.5 px type, and the room kept between two. */
const MARK_PX = {
  hour: 34,
  weekday: 22,
  'weekday-date': 38,
  date: 36,
} as const;
const MARK_GAP = 8;

/** A label that runs past the `n` bars goes to that edge; of two that touch, the earlier one is kept, or on 'ends' the last and first first. */
function spaced(
  marks: AxisMark[],
  band: number,
  n: number,
  keep: 'first' | 'ends',
): AxisMark[] {
  const room = n * band;
  const fitted = marks.map((m): AxisMark => {
    const w = MARK_PX[m.text];
    const x = m.at * band;
    if (m.align === 'middle' && x + w / 2 > room)
      return { ...m, align: 'end', at: n };
    if (m.align === 'middle' && x - w / 2 < 0)
      return { ...m, align: 'start', at: 0 };
    return m;
  });
  const span = (m: AxisMark): [number, number] => {
    const w = MARK_PX[m.text];
    const x = m.at * band;
    return m.align === 'start'
      ? [x, x + w]
      : m.align === 'end'
        ? [x - w, x]
        : [x - w / 2, x + w / 2];
  };
  // the order labels are tried in: they are kept unless one already kept touches them
  const order = fitted.map((_, i) => i);
  if (keep === 'ends' && order.length > 2)
    order.splice(0, order.length, order.length - 1, 0, ...order.slice(1, -1));
  const kept: number[] = [];
  for (const i of order) {
    const [from, to] = span(fitted[i]);
    const clash = kept.some((k) => {
      const [a, b] = span(fitted[k]);
      return from < b + MARK_GAP && a < to + MARK_GAP;
    });
    if (!clash) kept.push(i);
  }
  return kept.sort((a, b) => a - b).map((i) => fitted[i]);
}

/**
 * Where an enlarged row's time labels go: 6 AM / 12 PM on hours, one weekday per local day on
 * 6-hour slots, and a date every week (or so) on days and weeks, the last bar's at the right edge.
 * `band` is the width of one bar in px; `hourOf` the local hour (0-23) of a bar's start.
 */
export function axisMarks(
  unit: DemandUnit,
  starts: number[],
  band: number,
  hourOf: (at: number) => number,
): AxisMark[] {
  const n = starts.length;
  if (!n || band <= 0) return [];
  if (unit === 'hour')
    return spaced(
      starts.flatMap((at, i): AxisMark[] =>
        hourOf(at) % 6 === 0
          ? [{ at: i + 0.5, index: i, align: 'middle', text: 'hour' }]
          : [],
      ),
      band,
      n,
      'first',
    );
  if (unit === '6h') {
    // the day's name under its slots; a day too short to carry it (today, early) goes unnamed
    const text =
      band * 4 >= MARK_PX['weekday-date'] + MARK_GAP
        ? 'weekday-date'
        : 'weekday';
    const marks: AxisMark[] = [];
    for (let g = 0; g < n;) {
      let h = g;
      while (h + 1 < n && hourOf(starts[h + 1]) !== 0) h++;
      if ((h - g + 1) * band >= MARK_PX[text] / 2)
        marks.push({ at: (g + h + 1) / 2, index: g, align: 'middle', text });
      g = h + 1;
    }
    return spaced(marks, band, n, 'first');
  }
  if (n <= 8)
    return spaced(
      starts.map((_, i) => ({
        at: i + 0.5,
        index: i,
        align: 'middle',
        text:
          unit === 'week'
            ? 'date'
            : band >= MARK_PX['weekday-date'] + MARK_GAP
              ? 'weekday-date'
              : 'weekday',
      })),
      band,
      n,
      'first',
    );
  // bars between labels: the first, at the left edge, and the next must not touch either
  const bars = Math.max(1, (MARK_PX.date * 1.5 + MARK_GAP) / band - 0.5);
  const every = unit === 'day' ? 7 * Math.ceil(bars / 7) : Math.ceil(bars);
  const marks: AxisMark[] = [];
  for (let i = 0; i < n - 1; i += every)
    marks.push({
      at: i === 0 ? 0 : i + 0.5,
      index: i,
      align: i === 0 ? 'start' : 'middle',
      text: 'date',
    });
  marks.push({ at: n, index: n - 1, align: 'end', text: 'date' });
  return spaced(marks, band, n, 'ends');
}

export function changeText(change: number): string {
  const p = Math.round(Math.abs(change) * 100);
  return p === 0 ? '0%' : `${change < 0 ? '−' : '+'}${p}%`;
}

export type Headline = { text: string; tone: 'up' | 'down' | 'flat' };

/** All models, the last 7 days against the 7 before; null while there is no second week. */
export function totalChange(week: WeekChange | null): number | null {
  return !week || week.before <= 0 ? null : week.last / week.before - 1;
}

/** How a change reads: steady within STEADY of the week before, else up or down. */
export function changeTone(change: number | null): 'up' | 'down' | 'flat' {
  return change === null || Math.abs(change) < STEADY
    ? 'flat'
    : change > 0
      ? 'up'
      : 'down';
}

/** The answer line: the last 7 days against the 7 before; null while there is no second week. */
export function demandHeadline(week: WeekChange | null): Headline | null {
  const change = totalChange(week);
  if (change === null) return null;
  if (Math.abs(change) < STEADY)
    return { text: 'Steady on the week before', tone: 'flat' };
  const p = Math.round(Math.abs(change) * 100);
  return change < 0
    ? { text: `Down ${p}% on the week before`, tone: 'down' }
    : { text: `Up ${p}% on the week before`, tone: 'up' };
}

/** The model whose demand moved most (in tokens or requests, not percent), with its change. */
export function biggestMove(
  week: WeekChange | null,
  label: (id: string) => string,
  least = MOVE_MIN.requests,
): string | null {
  if (!week) return null;
  let best: { id: string; delta: number; change: number } | null = null;
  for (const [id, m] of Object.entries(week.models)) {
    if (m.change === null || m.last + m.before < least) continue;
    const delta = Math.abs(m.last - m.before);
    if (!best || delta > best.delta) best = { id, delta, change: m.change };
  }
  if (!best || Math.abs(best.change) < STEADY) return null;
  return `Biggest move: ${label(best.id)} ${changeText(best.change)}`;
}

/** The week change of one row (all models from `allWeek`, a model, or Other as the sum of its
 * models). */
export function rowChange(
  week: WeekChange | null,
  id: string,
  rest: string[],
  least = CHANGE_MIN.requests,
  allWeek: WeekChange | null = week,
): number | null {
  if (id === ALL) return totalChange(allWeek);
  if (!week) return null;
  if (id !== OTHER) return week.models[id]?.change ?? null;
  let last = 0,
    before = 0;
  for (const m of rest) {
    last += week.models[m]?.last ?? 0;
    before += week.models[m]?.before ?? 0;
  }
  return before >= least ? last / before - 1 : null;
}

/** Where the older file's hours end on a row, in bars from the left: on All when the two files
 * disagree for all models together, on a model's row when they disagree for it, on Other when they
 * do for one of its models. Null when the row shows no older hours, or they agree. */
export function olderBreak(
  older: OlderFile | null,
  id: string,
  rest: string[],
  buckets: DemandBucket[],
): number | null {
  if (!older) return null;
  const differs =
    id === ALL
      ? older.all
      : id === OTHER
        ? rest.some((m) => older.models.includes(m))
        : older.models.includes(id);
  if (!differs) return null;
  const i = buckets.findIndex((b) => b.to > older.until);
  if (i < 0) return null;
  const b = buckets[i];
  const at = i + Math.max(0, (older.until - b.from) / (b.to - b.from));
  return at > 0 ? at : null;
}

export const LABEL_TEXT: Record<DemandLabel, string> = {
  needs_machines: 'Needs machines',
  balanced: 'Balanced',
  crowded: 'Crowded',
  insufficient_data: 'Too little data',
};
export const REASON_TEXT: Record<TurnAway, string> = {
  no_free_machine: 'no free machine',
  too_slow: 'too slow',
  timed_out: 'timed out',
  too_large: 'too large',
  coordinator: 'Darkbloom side',
};
const percent = (v: number) =>
  `${(v * 100).toLocaleString('en-US', { maximumFractionDigits: v < 0.1 ? 1 : 0 })}%`;
const count = (v: number, digits = 0) =>
  v.toLocaleString('en-US', { maximumFractionDigits: digits });

/** The chip after a model's name: Darkbloom's label when it calls for a look. */
export function labelChip(
  f: ModelFacts | undefined,
): { text: string; tone: 'short' | 'crowded' } | null {
  if (f?.label === 'needs_machines')
    return { text: LABEL_TEXT.needs_machines, tone: 'short' };
  if (f?.label === 'crowded')
    return { text: LABEL_TEXT.crowded, tone: 'crowded' };
  return null;
}

/** Beside the day's answer size, the usual one when they differ by this share or more. */
export const USUAL_DIFFERS = 0.25;

/** " (usual N out)" when a model's answers this day are far from its usual size, else "". Short
 * answers on a busy model are why requests can look strong while pay is near zero (Oct 23). */
function usualOut(f: ModelFacts): string {
  const usual = f.completionUsual;
  if (usual === null || usual <= 0 || f.completion === null) return '';
  return Math.abs(f.completion / usual - 1) >= USUAL_DIFFERS
    ? ` (usual ${count(usual)} out)`
    : '';
}

/** The enlarged row's bar while the model is in a small-request wave on Macs like this one:
 * the share of its usual answer size they get now (0 to 1), with both sizes. */
export function answerSize(
  f: ModelFacts | undefined,
): { share: number; now: string; usual: string } | null {
  const w = f?.classWave;
  if (!w || !(w.usual > 0)) return null;
  return {
    share: Math.min(1, Math.max(0, w.completion / w.usual)),
    now: count(w.completion),
    usual: count(w.usual),
  };
}

/** An enlarged model row's line: its last 24 hours as Darkbloom published them. */
export function factsLine(
  f: ModelFacts,
  { lead = 'Last 24 hours', tokens = true } = {},
): string {
  const parts: string[] = [];
  if (f.label)
    parts.push(
      f.label === 'needs_machines' && f.short.of
        ? `${LABEL_TEXT.needs_machines} in ${f.short.hours} of the last ${f.short.of} hours`
        : LABEL_TEXT[f.label],
    );
  if (f.turnedAway)
    parts.push(
      `${percent(f.turnedAway)} turned away${f.reason ? ` (${REASON_TEXT[f.reason]})` : ''}`,
    );
  if (f.machines !== null)
    parts.push(
      `${count(f.machines, f.machines < 10 ? 1 : 0)} machines${f.busy === null ? '' : `, ${percent(f.busy)} busy`}`,
    );
  if (tokens && f.prompt !== null && f.completion !== null)
    parts.push(
      `${count(f.prompt)} in / ${count(f.completion)} out tokens a request${usualOut(f)}`,
    );
  return parts.length ? `${lead}: ${parts.join(' · ')}` : '';
}

const UNIT_WORDS: Record<DemandUnit, string> = {
  hour: 'per hour',
  '6h': 'per 6 hours',
  day: 'per day',
  week: 'per week',
};

/** The line that says what the bars are and the time they cover, so the range is never a guess:
 * "Requests per day, Sep 14 to Oct 23 (40 days)", or the last 24 hours. */
export function rangeLine(
  measure: DemandMeasure,
  unit: DemandUnit,
  buckets: Pick<DemandBucket, 'from' | 'to'>[],
  day: (at: number) => string,
): string {
  const word = measure === 'tokens' ? 'Tokens' : 'Requests';
  if (!buckets.length) return `${word} ${UNIT_WORDS[unit]}`;
  if (unit === 'hour') return `${word} ${UNIT_WORDS[unit]}, last 24 hours`;
  const first = buckets[0].from,
    last = buckets[buckets.length - 1].to;
  const days = Math.max(1, Math.round((last - first) / 86400));
  return `${word} ${UNIT_WORDS[unit]}, ${day(first)} to ${day(last - 1)} (${days} ${days === 1 ? 'day' : 'days'})`;
}

/** Why the model rows are empty at the left, said where the bars are: the whole network goes back
 * further than what Darkbloom lists by model. '' when the two start together. */
export function modelsGapNote(
  data: Pick<NetworkDemand, 'totals' | 'modelsStart' | 'measure'>,
  firstBar: number | undefined,
  day: (at: number) => string,
): string {
  if (
    !data.totals ||
    data.modelsStart === null ||
    firstBar === undefined ||
    data.modelsStart < firstBar + 86400
  )
    return '';
  const from = day(data.modelsStart);
  return data.measure === 'tokens'
    ? `The model rows start ${from}, when Darkbloom began publishing tokens by model, so they are empty before that. Choose Requests for longer model history.`
    : `The model rows start ${from}: Darkbloom did not list requests by model before that, so they are empty. The first row is the whole network.`;
}

/** How far back each part of the card reaches, in one line; '' while nothing is saved. */
export function historyLine(
  data: Pick<NetworkDemand, 'totals' | 'modelsStart'>,
  day: (at: number) => string,
): string {
  const parts: string[] = [];
  if (data.totals) parts.push(`whole network since ${day(data.totals.start)}`);
  if (data.modelsStart !== null)
    parts.push(`by model since ${day(data.modelsStart)}`);
  return parts.length ? `History: ${parts.join(' · ')}` : '';
}

/** The plain explanations under "About these numbers", one paragraph each. The older file's
 * footnote (olderText in the card) goes between the second and third. */
export function demandNotes(
  data: Pick<NetworkDemand, 'totals' | 'coverageStart'>,
  day: (at: number) => string,
): { count: string; first: string; gaps: string; keep: string } {
  return {
    count:
      'Requests count calls to a model, served or turned away. Tokens count the text in them, prompt plus answer. A 1-token call is still a whole request, so requests show how busy the network was and tokens how much work it did.',
    first: data.totals
      ? `The first row is the whole network: every request Darkbloom handled, private ones included, from the totals this Mac has saved since ${day(data.totals.start)}. The model rows are the requests Darkbloom lists by model, so they add up to less.`
      : 'The first row adds up the model rows. Darkbloom’s whole-network totals have not been saved on this Mac yet.',
    gaps: 'A gap means nothing was saved for those hours, or a model had too few requests to publish. It is never a zero. Each row has its own scale, with its tallest bar marked, so a small model’s rises and falls show: compare sizes by the numbers on the right.',
    keep: `Darkbloom keeps 30 days. This Mac saves what it reads, so the history keeps growing for as long as BloomGauge runs${data.coverageStart ? ` (saved since ${day(data.coverageStart)})` : ''}. The first days are Darkbloom’s daily totals, read once when BloomGauge first ran.`,
  };
}
