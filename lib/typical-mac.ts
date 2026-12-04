// "Typical Mac now" (Andrew, Oct 26): what the middle Mac of this Mac's class earned lately on a
// model, at a load like the row's, beside the Overview row's own figure. native/typical_mac.py
// builds it from the public network file's hourly rows (the median Mac's requests an hour x the
// file's price of a request, the middle of the hours at a similar load over the newest day or two,
// a figure only where there are enough of them); this file reads what the zones view sends
// (`typicalNow`). It replaced "shared ≈$0.16", the pooled curve of the weekly pay summaries other
// Macs send (last week's market, leaning to the best-paid senders), which sat beside this Mac's
// own $0.044 an hour while Macs like it earned about that. Display only: the Manager, the rings,
// Pays now and Analysis never read it.

/** typical_mac.BINS: the load bins a figure is kept for. */
export const TYPICAL_BINS = 8;
/** typical_mac.MIN_HOURS and MIN_MACS: a figure with fewer hours or Macs behind it is not shown,
 * whatever a backend sends. */
export const TYPICAL_MIN_HOURS = 3;
export const TYPICAL_MIN_MACS = 5;

export type TypicalBin = {
  /** The typical Mac's $/h at a load in the bin. */
  usd: number;
  /** Fresh hours at a similar load behind it. */
  hours: number;
  /** The fewest Macs of the class in any of those hours. */
  macs: number;
  /** Hours of the file read: 24 (the newest day) or 48. */
  window: number;
};

export type TypicalNow = {
  /** The end of the file's newest hour, epoch seconds. */
  at: number;
  /** Each load bin's lower edge (the last bin is open): the file's zone_edges. */
  edges: number[];
  /** Per model, a figure (or null: too few fresh hours) per load bin. */
  models: Record<string, (TypicalBin | null)[]>;
};

/** A figure read at a load: the bin's figure and the loads it covers (`high` null: open). */
export type TypicalAt = TypicalBin & { low: number; high: number | null };

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

function readBin(v: unknown): TypicalBin | null {
  if (
    !record(v) ||
    !finite(v.usd) ||
    v.usd < 0 ||
    !finite(v.hours) ||
    v.hours < TYPICAL_MIN_HOURS ||
    !finite(v.macs) ||
    v.macs < TYPICAL_MIN_MACS ||
    !finite(v.window) ||
    v.window <= 0
  )
    return null;
  return { usd: v.usd, hours: v.hours, macs: v.macs, window: v.window };
}

/** The zones view's `typicalNow` as sent, or null: none, an older backend, or edges that are not
 * the eight rising load bins from 0. A bin with fewer than TYPICAL_MIN_HOURS hours or
 * TYPICAL_MIN_MACS Macs behind it, a negative or non-finite figure, or a model with no bin left, is
 * dropped. */
export function readTypicalNow(v: unknown): TypicalNow | null {
  if (
    !record(v) ||
    !finite(v.at) ||
    !Array.isArray(v.edges) ||
    !record(v.models)
  )
    return null;
  const edges = v.edges;
  if (
    edges.length !== TYPICAL_BINS ||
    !edges.every(finite) ||
    edges[0] !== 0 ||
    edges.some((e, i) => i > 0 && e <= edges[i - 1])
  )
    return null;
  const models: Record<string, (TypicalBin | null)[]> = {};
  for (const [model, bins] of Object.entries(v.models)) {
    if (!Array.isArray(bins) || bins.length !== TYPICAL_BINS) continue;
    if (model === '__proto__') continue; // an own key of parsed JSON; assigning it would set the prototype
    const read = bins.map(readBin);
    if (read.some(Boolean)) models[model] = read;
  }
  return { at: v.at, edges: [...edges], models };
}

/** What the typical Mac of this class earned lately on `model` at `load` (demand per warm Mac):
 * the figure of the load bin the load falls in. null: no figure for the model, none for that bin
 * (too few fresh hours), or no load. */
export function typicalAt(
  typical: TypicalNow | null | undefined,
  model: string | null | undefined,
  load: number | null | undefined,
): TypicalAt | null {
  if (!typical || !model || !finite(load) || load < 0) return null;
  const bins = Object.hasOwn(typical.models, model)
    ? typical.models[model]
    : undefined;
  if (!bins) return null;
  let i = 0;
  while (i + 1 < typical.edges.length && load >= typical.edges[i + 1]) i++;
  const bin = bins[i];
  return bin
    ? { ...bin, low: typical.edges[i], high: typical.edges[i + 1] ?? null }
    : null;
}

/** The loads a figure covers, in words: "a load below 0.1", "a load of 0.25 to 0.5", "a load of 2
 * or more". */
export function loadBandText(at: Pick<TypicalAt, 'low' | 'high'>): string {
  if (at.high == null) return `a load of ${at.low} or more`;
  return at.low === 0
    ? `a load below ${at.high}`
    : `a load of ${at.low} to ${at.high}`;
}

/** The hours read, in words: "the last day" (24), "the last two days" (48). */
export function windowText(hours: number): string {
  if (hours === 24) return 'the last day';
  if (hours === 48) return 'the last two days';
  return `the last ${hours} hours`;
}

/** typical_mac.BAND_MIN_HOURS: a range from fewer hours is not shown, whatever a backend sends. */
export const TYPICAL_BAND_MIN_HOURS = 10;

/** The typical Mac's range on a model (Andrew, Oct 28): where 8 in 10 of the middle Mac's hours
 * landed over the newest day (else two), at any load, from this exact type else its chip. Pays now
 * draws it where this Mac has too few hours of its own. Display only. */
export type TypicalBand = {
  /** USD per hour. */
  low: number;
  mid: number;
  high: number;
  hours: number;
  macs: number;
  window: number;
  /** The class read: 'M5 Pro|48', or the chip's 'M5 Pro|all'. */
  group: string;
  /** Set when the range is Macs like yours over their last 60 minutes (native/live_group.py, Oct
   * 30): the epoch end of those 60 minutes. Real pay, from as few as one Mac; null: the hourly
   * public file's typical Mac. */
  live?: number | null;
};

/** A model-insights row's `typical`, or null: none, an older backend, too few hours or Macs, or
 * figures out of order. */
export function readTypicalBand(v: unknown): TypicalBand | null {
  // A live range (Macs like yours, last 60 minutes) stands on one hour and as few as one Mac.
  const live = record(v) && finite(v.live) && v.live > 0 ? v.live : null;
  if (
    !record(v) ||
    !finite(v.low) ||
    !finite(v.mid) ||
    !finite(v.high) ||
    !(0 <= v.low && v.low <= v.mid && v.mid <= v.high) ||
    !finite(v.hours) ||
    v.hours < (live ? 1 : TYPICAL_BAND_MIN_HOURS) ||
    !finite(v.macs) ||
    v.macs < (live ? 1 : TYPICAL_MIN_MACS) ||
    !finite(v.window) ||
    v.window <= 0 ||
    typeof v.group !== 'string' ||
    !/^M\d{1,2}( (Pro|Max|Ultra))?\|(\d+|all)$/.test(v.group)
  )
    return null;
  return {
    low: v.low,
    mid: v.mid,
    high: v.high,
    hours: v.hours,
    macs: v.macs,
    window: v.window,
    group: v.group,
    ...(live ? { live } : {}),
  };
}

/** "M5 Pro 48 GB Macs", "M5 Pro Macs" (a chip read at any memory). */
export function typicalGroupText(group: string): string {
  const [chip, memory] = group.split('|');
  return memory && memory !== 'all'
    ? `${chip} ${memory} GB Macs`
    : `${chip} Macs`;
}

/** One model's row of Macs like yours over their last 60 minutes (native/live_group.py, Oct 30):
 * what they were really paid per loaded hour, from as few as one Mac. */
export type LiveGroupRow = {
  /** USD per loaded hour. */
  usd: number;
  macs: number;
  loadedHours: number;
  /** Epoch end of the 60 minutes. */
  until: number;
  /** 'M5 Pro|48', else the chip's 'M5 Pro|all'. */
  group: string;
};

/** The views' `liveGroup` by model, or {}: none, an older backend, or rows that don't fit (each
 * left out alone). */
export function readLiveGroup(v: unknown): Record<string, LiveGroupRow> {
  const out: Record<string, LiveGroupRow> = {};
  if (!record(v) || !record(v.models)) return out;
  for (const [model, r] of Object.entries(v.models)) {
    if (model === '__proto__' || !record(r)) continue;
    if (
      !finite(r.usd) ||
      r.usd < 0 ||
      !finite(r.macs) ||
      r.macs < 1 ||
      !finite(r.loadedHours) ||
      r.loadedHours <= 0 ||
      !finite(r.until) ||
      typeof r.group !== 'string' ||
      !/^M\d{1,2}( (Pro|Max|Ultra))?\|(\d+|all)$/.test(r.group)
    )
      continue;
    out[model] = {
      usd: r.usd,
      macs: r.macs,
      loadedHours: r.loadedHours,
      until: r.until,
      group: r.group,
    };
  }
  return out;
}

/** "M5 Pro 48 GB Macs were paid about 6.1¢/h over their last 60 minutes (2 Macs, to 7:05 AM)":
 * the live line, `money` formatting the USD figure. */
export function liveGroupText(row: LiveGroupRow, money: (usd: number) => string): string {
  const to = new Date(row.until * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });
  return `${typicalGroupText(row.group)} were really paid about ${money(row.usd)}/h over their last 60 minutes (${row.macs} Mac${row.macs === 1 ? '' : 's'}, to ${to})`;
}
