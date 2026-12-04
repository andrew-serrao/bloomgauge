/**
 * Estimates for the Demand tab where this Mac has no figure of its own (Andrew, Oct 3: "Still
 * seeing no data ... for most of these", then "make sure there's data in each of those ... at
 * least a range based on estimates from whatever data we can get from any source", then "We
 * should only count Mac's in our earnings data that have the model loaded and can serve with no
 * issues. Then should be scaling that data based on load/warm provider").
 *
 * A model's next-hour forecast comes only from this Mac's own complete warm hours
 * (native/earnings_forecast.py). Where it has none, the outlook shows the strongest other figure,
 * always naming its source, never as this Mac's forecast. The $ is read AT A DEMAND LEVEL (requests
 * waiting or running per warm Mac): today's (Next hour), each band's (Historical demand). The
 * chain, strongest first:
 *
 *   class-bin     Macs like yours with the model loaded, $/h per Mac in the pressure bin that
 *                 holds that demand: the Model demand card's class rows (lib/pay-zones.ts
 *                 zoneTable: the network view's zones (ZONE_SPAN), else the Sep 27-Oct 1 poll table);
 *                 range = that bin and its neighbours (the rows have no spread within a bin)
 *   similar-bin   the same from a similar class (tableZones' stand-in), scaled, x0.6-1.7
 *   poll-bin      Strategy Lab's poll snapshot by pressure bin (loaded Macs only); range = the
 *                 bin's p25-p75. Per tier (this class, a similar class, all Macs) it comes before
 *                 the card's class rows: class poll, class-bin, similar poll, similar-bin, all poll
 *                 An empty level between two with data is read between them ("between demand
 *                 levels with data"); with data on one side only, that level ("nearest"). A bin
 *                 whose p75 is under its mean (or $0) "rarely earns": its average, no range.
 *   curve (class) BloomGauge's starting curve for this Mac's own class (shared-priors.json, not
 *                 'thin'), read at that demand: right after this class's own bins, before other
 *                 classes, all Macs and the flat averages (b52, Andrew Oct 3: use the starting
 *                 estimates wherever a Mac has little history of its own). Only ever this
 *                 class's curve: never the all-hardware one (Strategy Lab, Oct 3: fitted mostly
 *                 on Max and Ultra Macs, it is reached only for unusual or small Macs, where its
 *                 level misleads; a wider range doesn't fix a biased centre)
 * Other classes, all Macs, the curve and this Mac's old hours say "Rough estimate".
 *   ... then the flat figures, each said to be an "average over all demand levels":
 *   class         Macs like yours, the network view's ZONE_SPAN: ~average
 *   class-poll    Macs like yours, the poll snapshot (lib/model-usd-ranges.ts)
 *   stand-in      a similar class from the network view (scaled to this Mac, x0.6-1.7 range)
 *   fallback      this chip at any memory, from the network view: ~average
 *   similar-poll  a similar class in the poll (lib/similar-class.ts choose), scaled ... rough from
 *   all-poll      every Mac in the poll                                                  here on
 *   curve         this class's curve from few Macs so far ('thin') at the demand level, its
 *                 range widened (curvePay: demand_curves.predict's rule)
 *   own-old       this Mac's own older paid hours on the model, dated, x0.5-1.5
 *   thin-poll     the poll's 'all-thin' row: fewer Macs than its floor ("a few Macs")
 *
 * Network and poll figures are list-price request pay per Mac running the model (no base reward;
 * time loaded with no requests counts as $0). Demand: the demand scan's reading now
 * (`networkDemand`), else the view's live reading; its usual level around this time (30 days),
 * else the view's 7-day median this hour.
 *
 * Loaded Macs only (Andrew, Oct 3; Oct 6): the poll and the static table count only Macs with the
 * model loaded; the network view's rows say how theirs were counted (`method`: 'loaded', or
 * 'legacy' for the older figures that also counted Macs offering the model without it loaded).
 * A 'legacy' figure is never used: not its class rows (lib/pay-zones.ts zoneTable), not its hours
 * in a 7-day average (lib/macs-like-yours.ts loadedPay). On Oct 6 a 'legacy' Qwen 3.5 9B class
 * row read ~$0.19/hr on Andrew's Mac, 10x Gemma's figure on the same screen. Network figures for
 * a class none of whose Macs have the model loaded (the site's loaded share 0, or BloomGauge's
 * own readings: noLoadedMacs) would read $0, so they are skipped; with nothing else the estimate
 * says "No Macs like yours have this model loaded".
 *
 * Display only: nothing here reaches the Manager, the optimizer, a $ gate or a switch decision.
 */
import { approx } from './approx';
import {
  chipOf,
  classLabel,
  demandNow,
  loadedPay,
  loadedShareFor,
  MIN_BIN_HOURS,
  noLoadedMacs,
  payEstimate,
  sinceDay,
  SPIKE_RATIO,
  standInRange,
  weekMix,
  type NetworkView,
} from './macs-like-yours';
import {
  demandBands,
  forecastReading,
  outlookReading,
  readNetworkDemand,
  type EarningsOutlookModel,
  type NetworkDemand,
} from './earnings-outlook';
import {
  MODEL_USD_RANGES,
  type UsdRangeBin,
  type UsdRangeRow,
} from './model-usd-ranges';
import {
  MIN_BIN_WINDOWS,
  ZONE_SPAN,
  readLiveZones,
  rowEstimate,
  shortKey,
  tableZones,
  zoneTable,
  type ZoneTable,
} from './pay-zones';
import {
  PAY_ZONE_BIN_EDGES,
  PAY_ZONE_TABLE,
  PAY_ZONE_TABLE_RANGE,
} from './pay-zone-table';
import {
  choose,
  modelOk,
  RANGE_HIGH,
  RANGE_LOW,
  ratio as standInRatio,
} from './similar-class';

/** The demand scan's reading counts as "now" for 90 s, as the outlook's own current demand. */
export const NETWORK_DEMAND_FRESH_SECONDS = 90;
/** The network view's live reading counts as "now" for 5 minutes. */
export const VIEW_DEMAND_FRESH_SECONDS = 300;
/** The page's clock is set when the outlook arrives; the view can be read a little later, and a
 * phone's clock can differ from the Mac's by a few seconds. */
const CLOCK_SLACK_SECONDS = 60;
const recentAt = (at: number, now: number, limit: number) =>
  now - at > -CLOCK_SLACK_SECONDS && now - at < limit;
/** A network-view $ figure needs this many published hours for the model in the last 7 days:
 * the floor a demand level needs on Macs like yours (20 class-hours). */
export const NETWORK_PAY_MIN_HOURS = MIN_BIN_HOURS;
/** This Mac's older history: complete hours, else at least half an hour of paired warm time. */
export const OWN_MIN_HOURS = 0.5;
/** Weaker sources get wider ranges. */
export const OWN_RANGE: [number, number] = [0.5, 1.5];
export const CURVE_RANGE: [number, number] = [0.5, 1.5];
const CURVE_FLOOR = 0.01;
const CURVE_SATURATION = 2;
/** A starting curve's spread, as native/demand_curves.predict reads one for a model never run on
 * this Mac: the range always spans the estimate; measured on other Macs of this class; wider
 * again from few Macs ('thin'); outside the demand it was measured at (pressureSpan) it widens
 * by e^(half the log distance), and past ~1.4x it says so. */
export const CURVE_SPAN: [number, number] = [0.85, 1.15];
export const CURVE_SAME: [number, number] = [0.7, 1.3];
export const CURVE_THIN: [number, number] = [0.8, 1.25];
const CURVE_EXTRAPOLATION_LOG = 0.35;

export type NetworkEstimateDemand = {
  /** Requests waiting or running per warm Mac. */
  now: number | null;
  at: number | null;
  active: number | null;
  queued: number | null;
  warm: number | null;
  usual: number | null;
  /** daytype_hour (name kept; now the same local hour over 7 days, the glossary's usual); all_hours: all hours, 30
   * days; week_hour: the network view's median at this hour over 7 days. */
  usualBasis: 'daytype_hour' | 'all_hours' | 'week_hour' | null;
  usualDays: number;
  spike: boolean;
};
/** Where a figure is read: today's demand (or its usual level when there's no reading now), or
 * one of Historical demand's bands [pressure, high). */
export type DemandAt = {
  kind: 'now' | 'usual' | 'band';
  pressure: number;
  high: number | null;
};
export type PaySource =
  | 'class-bin'
  | 'similar-bin'
  | 'poll-bin'
  | 'class'
  | 'class-poll'
  | 'stand-in'
  | 'fallback'
  | 'similar-poll'
  | 'all-poll'
  | 'curve'
  | 'own-old'
  | 'thin-poll';
export type NetworkEstimatePay = {
  source: PaySource;
  /** A point figure (the network view's 7-day average for this Mac's class), else null. */
  usd: number | null;
  /** The figure as a range (every source but 'class' and 'fallback'). */
  range: [number, number] | null;
  /** A weaker source, labelled "rough estimate". */
  rough: boolean;
  /** Whose Macs: a class ('M5 Pro|48'), or null for all Macs, this Mac or the curve. */
  cls: string | null;
  /** Network-view published hours, or this Mac's hours ('own-old'). */
  hours: number | null;
  /** The network-view sources: the start of the average when the hosted file's pay epoch cut
   * the 7 days short (macs-like-yours averageFrom); null/absent: the whole 7 days. */
  since?: number | null;
  /** Poll rows: 10-minute windows and Macs per window. */
  windows: number | null;
  macs: number | null;
  /** 'own-old': the latest of those hours. */
  asOf: number | null;
  /** 'own-old': complete hours (else paired warm time). 'curve': this Mac's hardware class. */
  exact: boolean;
  /** 'curve': built from few Macs so far (shared-priors.json 'thin'). */
  thin?: boolean;
  /** 'curve': days of data behind it, when the file says. */
  days?: number | null;
  /** 'curve': read outside the demand it was measured at (its range is wider). */
  beyond?: boolean;
  /** Most hours earned $0 (a starting curve's paysRarely, or a poll bin whose p75 is under its
   * mean): said as "rarely earns: most hours $0, about $X/hr on average", never as a range. */
  rarely?: boolean;
  /** By demand level (the *-bin sources, and the curve): where it was read. */
  at?: DemandAt;
  /** The *-bin sources: the pressure bins used [low edge, high edge (null: open)]. */
  bin?: [number, number | null];
  /** The *-bin sources: that demand level had no data, so this is the nearest level that does. */
  nearest?: boolean;
  /** The *-bin sources: that demand level had no data but the levels on either side do, so the
   * figure is read between them (these two levels). */
  between?: [[number, number | null], [number, number | null]];
  /** 'curve': Darkbloom's network-wide scale (StartingCurve.scale), not this class's curve. */
  scale?: boolean;
  /** The *-bin sources: whose Macs (this class, a similar one, all Macs) and which data. */
  who?: 'like' | 'similar' | 'all';
  from?: 'network' | 'table' | 'poll';
  /** How its Macs were counted: 'loaded' (the poll, the static table, network rows and hours that
   * say so); null/absent: not said (an older backend or file). Figures the site still counts the
   * older way ('legacy') are never used (Andrew, Oct 6). */
  method?: 'loaded' | null;
  /** No Macs like yours have the model loaded, so this comes from elsewhere (noLoadedMacs). */
  noneLoaded?: boolean;
};
/** none-loaded: no source but Macs like yours, and none of them have the model loaded. */
export type NoPay = 'no-fit' | 'none' | 'none-loaded' | null;
export type NetworkEstimate = {
  demand: NetworkEstimateDemand | null;
  pay: NetworkEstimatePay | null;
  /** Why there is no $ figure: the model can't run on this Mac, or no source has one. */
  noPay: NoPay;
  /** 'no-fit': why (lib/macs-like-yours whyLabel's key). */
  why: string | null;
  /** `showUnfit`: this model can't run on this Mac; the figure is the network's, for reference. */
  cantRun?: boolean;
};
/** A starting curve (native/earnings_outlook.starting_curve): $/warm hr =
 * level * (min(pressure, 2) + 0.01) ** exponent, times range for its spread. */
export type StartingCurve = {
  level: number;
  exponent: number;
  range: [number, number] | null;
  sameHardware: boolean;
  /** Few Macs behind it so far (wider range, "few Macs so far"). */
  thin: boolean;
  /** Most hours earned $0 (its range is [0, p90]): "rarely earns". */
  paysRarely: boolean;
  /** About how many Macs had it loaded at a time, when the file says. */
  macs: number | null;
  /** Days of data behind it, when the file says. */
  days: number | null;
  /** The demand per warm Mac it was measured at [min, max], when the file says. */
  span: [number, number] | null;
  /** 'network': not a class's curve but Darkbloom's network-wide pay per loaded Mac (any class),
   * for a model this Mac's class has no curve for (native/network_supply_demand.scales). Rough. */
  scale?: 'network';
};
export type OwnHistory = {
  usd: number;
  hours: number;
  asOf: number | null;
  complete: boolean;
};
export type Poll = typeof MODEL_USD_RANGES;
export type Extras = {
  curve?: StartingCurve | null;
  own?: OwnHistory | null;
  /** The poll snapshot (tests pass their own). */
  poll?: Poll;
  /** The card's class rows (default: viewZoneTable(view); tests pass their own). */
  table?: ZoneTable;
  /** Where to read the $ (Historical demand's band); default: today's demand. */
  at?: DemandAt | null;
  /** A model that can't run on this Mac still gets the network's figure, marked `cantRun`
   * (the Network table's Next hr, Andrew Oct 23); default: no figure, "Can't run". */
  showUnfit?: boolean;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

const pair = (v: unknown): [number, number] | null =>
  Array.isArray(v) &&
  v.length === 2 &&
  finite(v[0]) &&
  finite(v[1]) &&
  v[0] >= 0 &&
  v[1] >= v[0]
    ? [v[0], v[1]]
    : null;

/** startingCurve, read defensively: null when missing or malformed. Its optional fields are
 * dropped when malformed; anything but a clean false for `thin` reads as few Macs. */
export function readStartingCurve(v: unknown): StartingCurve | null {
  if (!record(v)) return null;
  const { level, exponent, range, macs, days } = v;
  if (!finite(level) || level < 0 || level > 5) return null;
  if (!finite(exponent) || exponent < 0 || exponent > 2) return null;
  return {
    level,
    exponent,
    range: pair(range),
    sameHardware: v.sameHardware === true,
    thin: v.thin != null && v.thin !== false,
    paysRarely: v.paysRarely != null && v.paysRarely !== false,
    macs:
      Number.isInteger(macs) && (macs as number) > 0 ? (macs as number) : null,
    days:
      Number.isInteger(days) && (days as number) > 0 ? (days as number) : null,
    span: pair(v.pressureSpan),
    ...(v.scale === 'network' ? { scale: 'network' as const } : {}),
  };
}

/** One model's starting curve from a response's `startingCurves` map (the collector's
 * starting_curves: Model demand card, History tab, Demand & earnings), read defensively. */
export function startingCurveFor(
  curves: unknown,
  model: string | null | undefined,
): StartingCurve | null {
  return record(curves) && model && Object.hasOwn(curves, model)
    ? readStartingCurve(curves[model])
    : null;
}

/** This class's starting curve read at a demand level (a band: across it, to 2 where it
 * saturates), with its spread (CURVE_* above). null: no finite figure, or not this class's curve
 * (an all-hardware one is never shown). */
export function curvePay(
  c: StartingCurve,
  at: DemandAt,
): NetworkEstimatePay | null {
  if (!c.sameHardware && c.scale !== 'network') return null;
  const x = (p: number) => Math.log(Math.max(0, p) + CURVE_FLOOR);
  const value = (p: number) =>
    c.level *
    (Math.min(Math.max(0, p), CURVE_SATURATION) + CURVE_FLOOR) ** c.exponent;
  const outside = (p: number) =>
    c.span ? Math.max(0, x(c.span[0]) - x(p), x(p) - x(c.span[1])) : 0;
  const pLow = at.pressure,
    pHigh = at.kind === 'band' ? (at.high ?? CURVE_SATURATION) : at.pressure;
  const lo = value(pLow),
    hi = value(pHigh);
  let [a, b] = c.range ?? CURVE_RANGE;
  a = Math.min(a, CURVE_SPAN[0]);
  b = Math.max(b, CURVE_SPAN[1]);
  a *= CURVE_SAME[0];
  b *= CURVE_SAME[1];
  if (c.thin) {
    a *= CURVE_THIN[0];
    b *= CURVE_THIN[1];
  }
  const oLow = outside(pLow),
    oHigh = outside(pHigh);
  const range: [number, number] = [
    (lo * a) / Math.exp(0.5 * oLow),
    hi * b * Math.exp(0.5 * oHigh),
  ];
  if (!finite(range[0]) || !finite(range[1])) return null;
  return pay('curve', {
    // The curve's own level is its average; with most hours $0 it is said as such (rarely).
    usd: c.paysRarely ? (lo + hi) / 2 : null,
    range,
    exact: c.sameHardware,
    ...(c.scale === 'network' ? { scale: true } : {}),
    thin: c.thin,
    rarely: c.paysRarely,
    beyond: Math.max(oLow, oHigh) > CURVE_EXTRAPOLATION_LOG,
    macs: c.macs,
    days: c.days,
    at,
  });
}

/** This Mac's own paid history on the model, however old: its complete warm hours (the
 * forecast's historical fallback), else the paired warm time in the outlook's bands. */
export function ownHistory(model: EarningsOutlookModel): OwnHistory | null {
  const h = model.forecast?.historicalFallback;
  if (h && finite(h.usdPerWarmHour) && h.observedHours >= 1)
    return {
      usd: h.usdPerWarmHour,
      hours: h.observedHours,
      asOf: h.asOf,
      complete: true,
    };
  let hours = 0,
    usd = 0,
    asOf: number | null = null;
  for (const b of model.bands ?? []) {
    if (!finite(b.hours) || !finite(b.usd) || b.hours <= 0) continue;
    hours += b.hours;
    usd += b.usd;
    if (finite(b.asOf)) asOf = Math.max(asOf ?? 0, b.asOf);
  }
  return hours >= OWN_MIN_HOURS
    ? { usd: usd / hours, hours, asOf, complete: false }
    : null;
}

function demandOf(
  model: string,
  demand: NetworkDemand | null,
  view: NetworkView | null,
  now: number,
  stale: boolean,
): NetworkEstimateDemand | null {
  const vm =
    view?.status === 'ok' ? view.models.find((m) => m.id === model) : undefined;
  let reading: Pick<
    NetworkEstimateDemand,
    'now' | 'at' | 'active' | 'queued' | 'warm'
  > | null = null;
  if (
    !stale &&
    demand?.pressure != null &&
    demand.observedAt != null &&
    recentAt(demand.observedAt, now, NETWORK_DEMAND_FRESH_SECONDS)
  )
    reading = {
      now: demand.pressure,
      at: demand.observedAt,
      active: demand.active,
      queued: demand.queued,
      warm: demand.warm,
    };
  else if (
    !stale &&
    vm &&
    vm.pressureNowSource === 'live' &&
    finite(vm.pressureNow) &&
    vm.pressureNow >= 0 &&
    finite(vm.pressureNowAt) &&
    recentAt(vm.pressureNowAt, now, VIEW_DEMAND_FRESH_SECONDS)
  )
    reading = {
      now: vm.pressureNow,
      at: vm.pressureNowAt,
      active: null,
      queued: null,
      warm: null,
    };
  let usual: number | null = null,
    usualBasis: NetworkEstimateDemand['usualBasis'] = null,
    usualDays = 0;
  if (demand?.usualPressure != null && demand.usualScope) {
    usual = demand.usualPressure;
    usualBasis = demand.usualScope;
    usualDays = demand.usualDays;
  } else if (vm?.fits && view) {
    const d = demandNow(
      vm,
      view.start,
      now,
      undefined,
      undefined,
      view.payEpoch,
    );
    if (d.usual != null) {
      usual = d.usual;
      usualBasis = 'week_hour';
      usualDays = d.days;
    }
  }
  if (!reading && usual == null) return null;
  const current = reading?.now ?? null;
  return {
    now: current,
    at: reading?.at ?? null,
    active: reading?.active ?? null,
    queued: reading?.queued ?? null,
    warm: reading?.warm ?? null,
    usual,
    usualBasis,
    usualDays,
    spike:
      current != null &&
      usual != null &&
      current > 0 &&
      usual > 0 &&
      current >= SPIKE_RATIO * usual,
  };
}

/** "Network estimate": Macs of this Mac's own class (or chip). Other classes, all Macs, the
 * starting curve and this Mac's old hours are a "Rough estimate". */
const STRONG: PaySource[] = ['class-bin', 'class', 'class-poll', 'fallback'];
const pay = (
  source: PaySource,
  fields: Partial<NetworkEstimatePay>,
): NetworkEstimatePay => ({
  source,
  usd: null,
  range: null,
  rough: !STRONG.includes(source),
  cls: null,
  hours: null,
  windows: null,
  macs: null,
  asOf: null,
  exact: false,
  ...fields,
});
const pollPay = (
  source: PaySource,
  row: UsdRangeRow,
  cls: string | null,
  ratio = 1,
) =>
  pay(source, {
    range: [row.low * ratio, row.high * ratio],
    cls,
    windows: row.windows,
    macs: row.macs,
    method: 'loaded', // the poll counts only Macs with the model loaded
  });

// -- By demand level ----------------------------------------------------------------------

const tables = new WeakMap<object, ZoneTable>();
/** The Model demand card's class rows for this view: its classZones (the hosted network view's
 * zones for this chip's classes, ZONE_SPAN, sent with GET /api/network/view) over the static Sep
 * 27-Oct 1 table (lib/pay-zones.ts zoneTable, the same mix the card uses). */
export function viewZoneTable(view: NetworkView | null): ZoneTable {
  if (!view) return PAY_ZONE_TABLE;
  let t = tables.get(view);
  if (!t) {
    t = zoneTable(readLiveZones((view as { classZones?: unknown }).classZones));
    tables.set(view, t);
  }
  return t;
}

const mean = (xs: number[]) => xs.reduce((a, b) => a + b, 0) / xs.length;
const binOf = (edges: number[], p: number) =>
  edges.reduce((i, e, j) => (p >= e ? j : i), 0);
const binsIn = (edges: number[], low: number, high: number | null) =>
  edges.flatMap((e, j) =>
    e < (high ?? Infinity) && (edges[j + 1] ?? Infinity) > low ? [j] : [],
  );
type Picked = {
  bins: number[];
  nearest: boolean;
  /** No data at the level, but on both sides: [below, above], read at `t` between them (0 at
   * the lower level's top edge, 1 at the upper level's bottom edge). */
  between?: [number, number];
  t?: number;
};
/** The bins a demand level falls in that have data; none, but data on both sides: between them
 * (`between`; Strategy Lab, Oct 3: the nearest level alone read high, e.g. Qwen3.8 at 0.89 took
 * 1–1.5's $0.19 where 0.5–0.75 paid $0.128); data on one side only: that level (`nearest`). */
function pickBins(
  edges: number[],
  has: (i: number) => boolean,
  at: DemandAt,
): Picked | null {
  const want =
    at.kind === 'band'
      ? binsIn(edges, at.pressure, at.high)
      : [binOf(edges, at.pressure)];
  const hit = want.filter(has);
  if (hit.length) return { bins: hit, nearest: false };
  const lo = Math.min(...want) - 1,
    hi = Math.max(...want) + 1;
  const below = lo >= 0 && has(lo),
    above = hi < edges.length && has(hi);
  if (!below && !above) return null;
  if (below && above) {
    // Both sides have data: read between them, at the reading (a band: at its middle).
    const p =
      at.kind === 'band' && at.high != null
        ? (at.pressure + at.high) / 2
        : at.pressure;
    const x0 = edges[lo + 1],
      x1 = edges[hi];
    const t = x1 > x0 ? Math.min(1, Math.max(0, (p - x0) / (x1 - x0))) : 0.5;
    return { bins: want, nearest: false, between: [lo, hi], t };
  }
  return { bins: [below ? lo : hi], nearest: true };
}
const edgeSpan = (edges: number[], bins: number[]): [number, number | null] => [
  edges[Math.min(...bins)],
  edges[Math.max(...bins) + 1] ?? null,
];

/** Mean $/h per Mac in the pressure bins (one class row's `usd`) at a demand level, with a range
 * from those bins and, for a single bin, its neighbours. null: no bin with data there or next
 * to it. */
export function readBins(
  usd: (number | null)[],
  at: DemandAt,
  edges: number[] = PAY_ZONE_BIN_EDGES,
): {
  usd: number;
  range: [number, number];
  bin: [number, number | null];
  nearest: boolean;
  between?: [[number, number | null], [number, number | null]];
} | null {
  const has = (i: number) => finite(usd[i]);
  const picked = pickBins(edges, has, at);
  if (!picked) return null;
  const { bins, nearest } = picked;
  if (picked.between) {
    const [a, b] = picked.between;
    const va = usd[a] as number,
      vb = usd[b] as number;
    return {
      usd: va + (vb - va) * (picked.t ?? 0.5),
      range: [Math.min(va, vb), Math.max(va, vb)],
      bin: edgeSpan(edges, bins),
      nearest: false,
      between: [edgeSpan(edges, [a]), edgeSpan(edges, [b])],
    };
  }
  const spread = (
    bins.length > 1 ? bins : [bins[0] - 1, bins[0], bins[0] + 1]
  ).filter(has);
  const values = spread.map((i) => usd[i] as number);
  return {
    usd: mean(bins.map((i) => usd[i] as number)),
    range: [Math.min(...values), Math.max(...values)],
    bin: edgeSpan(edges, bins),
    nearest,
  };
}

/** Macs like yours (or a similar class) by demand level, from the card's class rows. */
function zonePay(
  model: string,
  cell: string | null,
  table: ZoneTable,
  at: DemandAt,
): NetworkEstimatePay | null {
  const zones = tableZones(model, cell, table);
  if ((zones.source !== 'class' && zones.source !== 'similar') || !zones.cell)
    return null;
  // Loaded Macs only (Andrew, Oct 6): zoneTable leaves 'legacy' rows out; never one here either.
  if (zones.from === 'network' && zones.method === 'legacy') return null;
  const row = table[zones.cell]?.models[shortKey(model)];
  const r = row ? readBins(row.usd, at) : null;
  if (!r) return null;
  const similar = zones.source === 'similar';
  const k = similar && zones.for ? standInRatio(zones.for, zones.cell) : 1;
  let usd = r.usd * k;
  if (at.kind !== 'band' && !r.nearest && !r.between) {
    // One bin at a reading: exactly the Model demand card's figure (rowEstimate).
    const e = rowEstimate(
      model,
      zones,
      undefined,
      null,
      { serving: false, pressure: at.pressure, load: null, warm: null },
      table,
    );
    if (e) usd = e.usd;
  }
  return pay(similar ? 'similar-bin' : 'class-bin', {
    usd,
    range: similar
      ? [r.range[0] * k * RANGE_LOW, r.range[1] * k * RANGE_HIGH]
      : [r.range[0] * k, r.range[1] * k],
    cls: zones.cell,
    at,
    bin: r.bin,
    nearest: r.nearest,
    ...(r.between ? { between: r.between } : {}),
    who: similar ? 'similar' : 'like',
    from: zones.from ?? 'table',
    method:
      zones.from === 'network'
        ? zones.method === 'loaded'
          ? 'loaded'
          : null
        : 'loaded',
  });
}

/** The poll snapshot by demand level, when it has bins, for one tier: this class ('like'), a
 * similar one (lib/similar-class.ts choose, scaled by memory speed) or all Macs. A bin counts with
 * MIN_BIN_WINDOWS ten-minute windows; its range is its own p25-p75. */
function pollBinPay(
  model: string,
  cell: string | null,
  poll: Poll,
  at: DemandAt,
  who: 'like' | 'similar' | 'all',
): NetworkEstimatePay | null {
  const edges = poll.edges;
  const rows = poll.models[model];
  if (!edges?.length || !rows) return null;
  let cls: string | null = null,
    k = 1;
  if (who === 'like') cls = cell;
  else if (who === 'similar' && cell) {
    const s = choose(
      cell,
      Object.keys(rows).filter((c) => !c.startsWith('all') && rows[c].bins),
    );
    if (!s || !modelOk(model, cell, s.cell)) return null;
    cls = s.cell;
    k = s.ratio;
  }
  const bins = (who === 'all' ? rows.all : cls ? rows[cls] : undefined)?.bins;
  if (!bins || bins.length !== edges.length) return null;
  const ok = (i: number) => (bins[i]?.windows ?? 0) >= MIN_BIN_WINDOWS;
  const picked = pickBins(edges, ok, at);
  if (!picked) return null;
  const used = (picked.between ?? picked.bins).map(
    (i) => bins[i] as UsdRangeBin,
  );
  const usd =
    (picked.between
      ? used[0].mean + (used[1].mean - used[0].mean) * (picked.t ?? 0.5)
      : mean(used.map((b) => b.mean))) * k;
  const range: [number, number] = [
    Math.min(...used.map((b) => b.low)) * k,
    Math.max(...used.map((b) => b.high)) * k,
  ];
  return pay('poll-bin', {
    usd,
    range,
    // Most windows earned $0 (the p75 is under the mean, or $0): the average, said as such.
    rarely: range[1] === 0 || range[1] < usd,
    bin: edgeSpan(edges, picked.bins),
    nearest: picked.nearest,
    ...(picked.between
      ? {
          between: [
            edgeSpan(edges, [picked.between[0]]),
            edgeSpan(edges, [picked.between[1]]),
          ] as [[number, number | null], [number, number | null]],
        }
      : {}),
    windows: used.reduce((a, b) => a + b.windows, 0),
    macs: mean(used.map((b) => b.macs)),
    cls: who === 'all' ? null : cls,
    at,
    who,
    from: 'poll',
    rough: who !== 'like',
    method: 'loaded',
  });
}

/** Network figures (this class's or chip's hourly rows, or a class row from the network view) for
 * a class none of whose Macs have the model loaded: they would read $0 from Macs that only offer
 * it, so they are not used. `none`: noLoadedMacs for the model's own figures (this class). */
function emptyNetwork(
  view: NetworkView | null,
  p: NetworkEstimatePay | null,
  none: boolean,
) {
  if (!p) return false;
  const network =
    p.from === 'network' ||
    p.source === 'class' ||
    p.source === 'fallback' ||
    p.source === 'stand-in';
  if (!network) return false;
  if (loadedShareFor(view, p.cls) === 0) return true;
  return (
    none &&
    (p.who === 'like' || p.source === 'class' || p.source === 'fallback')
  );
}

function payOf(
  model: string,
  view: NetworkView | null,
  demand: NetworkEstimateDemand | null,
  extras: Extras,
): { pay: NetworkEstimatePay | null; noPay: NoPay; why: string | null } {
  const ok = view?.status === 'ok' ? view : null;
  // Its $ hours counted only from Macs with it loaded (Andrew, Oct 6): 'legacy' hours left out.
  const raw = ok?.models.find((m) => m.id === model);
  const unfit = !!raw && !raw.fits;
  if (unfit && !extras.showUnfit)
    return { pay: null, noPay: 'no-fit', why: raw.why };
  const vm = raw && !unfit ? loadedPay(raw) : undefined;
  // No Macs like yours have it loaded (Andrew, Oct 3): their network figures are $0 from Macs
  // that only offer it, never shown as pay; another source says so (noneLoaded).
  const none = !!(ok && vm && noLoadedMacs(ok, vm));
  const empty = (p: NetworkEstimatePay | null) =>
    emptyNetwork(ok, p, none) ? null : p;
  const noneHere = none || (!!ok?.cell && loadedShareFor(ok, ok.cell) === 0);
  // From elsewhere (another class, all Macs, the curve, this Mac's past): say none here have it.
  const found = (p: NetworkEstimatePay) => ({
    pay:
      noneHere && p.who !== 'like' && p.source !== 'class-poll'
        ? { ...p, noneLoaded: true }
        : p,
    noPay: null,
    why: null,
  });
  const poll = extras.poll ?? MODEL_USD_RANGES;
  const at: DemandAt | null =
    extras.at ??
    (demand?.now != null
      ? { kind: 'now', pressure: demand.now, high: null }
      : demand?.usual != null
        ? { kind: 'usual', pressure: demand.usual, high: null }
        : null);
  // By demand level first (Andrew, Oct 3): Macs with the model loaded, at this load. Per tier
  // (this class, a similar class, all Macs) the Model demand card's class rows (the network
  // view's ZONE_SPAN over the Oct 1-Oct 20 table, zoneTable) come before the Oct 20 poll's
  // loaded-only bins with their own spread: the card's order, so one model at one load reads the
  // same here and there (1.61; before, the poll's bins came first).
  // This Mac's class's own starting curve (not 'thin') comes right after its class's bins: the
  // same kind of figure (Macs like yours with the model loaded, at this load), smoothed across
  // demand levels, so it fills levels the bins don't have before other classes or all Macs do.
  // Never an all-hardware curve (see the header).
  const c = extras.curve?.sameHardware ? extras.curve : null;
  // Darkbloom's network-wide scale, for a model this class has no curve for: after the poll's
  // similar class, before the frozen all-Macs poll (rough, a range).
  const scale = extras.curve?.scale === 'network' ? extras.curve : null;
  if (at) {
    const cell = ok?.cell ?? null;
    const zone = empty(
      zonePay(model, cell, extras.table ?? viewZoneTable(ok), at),
    );
    const byLevel =
      (zone?.who === 'like' ? zone : null) ??
      pollBinPay(model, cell, poll, at, 'like') ??
      (c && !c.thin ? curvePay(c, at) : null) ??
      zone ??
      pollBinPay(model, cell, poll, at, 'similar') ??
      (scale ? curvePay(scale, at) : null) ??
      pollBinPay(model, cell, poll, at, 'all');
    if (byLevel) return found(byLevel);
  }
  // Flat figures, averaged over all demand levels. The network view: the same 7-day average
  // the Macs like yours tab shows, at its own time.
  let live: NetworkEstimatePay | null = null;
  if (ok && vm?.priced && vm.publishedHours) {
    const p = payEstimate(vm, ok.start, ok.at, undefined, ok.payEpoch);
    if (
      p.average != null &&
      finite(p.average) &&
      p.hours >= NETWORK_PAY_MIN_HOURS
    ) {
      const stand = vm.standIn ? (ok.standIn ?? null) : null;
      // How the Macs behind the 7-day average were counted (the same hours): loaded only, as
      // loadedPay left the 'legacy' hours empty; null when the file doesn't say.
      const method = weekMix(ok, vm).loaded > 0 ? 'loaded' : null;
      live = stand
        ? pay('stand-in', {
            range: standInRange(p.average, stand),
            cls: stand.cell,
            hours: p.hours,
            since: p.since,
            method,
          })
        : vm.fallback
          ? pay('fallback', {
              usd: p.average,
              cls: vm.cls ?? ok.cell,
              hours: p.hours,
              since: p.since,
              method,
            })
          : pay('class', {
              usd: p.average,
              cls: vm.cls ?? ok.cell,
              hours: p.hours,
              since: p.since,
              method,
            });
      live = empty(live);
    }
  }
  if (live?.source === 'class') return found(live);
  const rows = poll.models[model];
  const cell = ok?.cell ?? null;
  if (cell && rows?.[cell])
    return found(pollPay('class-poll', rows[cell], cell));
  if (live) return found(live);
  if (cell && rows) {
    const s = choose(
      cell,
      Object.keys(rows).filter((k) => !k.startsWith('all')),
    );
    if (s && rows[s.cell] && modelOk(model, cell, s.cell))
      return found(pollPay('similar-poll', rows[s.cell], s.cell, s.ratio));
  }
  if (rows?.all) return found(pollPay('all-poll', rows.all, null));
  // This class's curve from few Macs so far: wider and labelled.
  const curve = c && at ? curvePay(c, at) : null;
  if (curve) return found(curve);
  const own = extras.own;
  if (own)
    return found(
      pay('own-old', {
        range: [own.usd * OWN_RANGE[0], own.usd * OWN_RANGE[1]],
        hours: own.hours,
        asOf: own.asOf,
        exact: own.complete,
      }),
    );
  if (rows?.['all-thin'])
    return found(pollPay('thin-poll', rows['all-thin'], null));
  return { pay: null, noPay: noneHere ? 'none-loaded' : 'none', why: null };
}

/** The estimate for a model, or null when nothing at all is known (the outlook then reads as
 * before). Callers use it only where this Mac has no next-hour forecast. */
export function networkEstimate(
  model: string,
  demand: NetworkDemand | null,
  view: NetworkView | null,
  now: number,
  stale = false,
  extras: Extras = {},
): NetworkEstimate | null {
  const d = demandOf(model, demand, view, now, stale);
  const { pay: p, noPay, why } = payOf(model, view, d, extras);
  if (!d && !p && noPay !== 'no-fit' && noPay !== 'none-loaded') return null;
  const cantRun =
    !!extras.showUnfit &&
    view?.status === 'ok' &&
    view.models.some((m) => m.id === model && !m.fits);
  return { demand: d, pay: p, noPay, why, ...(cantRun ? { cantRun } : {}) };
}

/** The outlook's rule: an estimate only where this Mac has no next-hour rate. A model with a
 * forecast of its own keeps it unchanged and gets none. */
export function forecastEstimate(
  model: EarningsOutlookModel,
  view: NetworkView | null,
  now: number,
  stale = false,
  poll?: Poll,
  table?: ZoneTable,
  showUnfit = false,
): NetworkEstimate | null {
  if (forecastReading(model, now, stale).rate != null) return null;
  return networkEstimate(
    model.model,
    readNetworkDemand(model.networkDemand),
    view,
    now,
    stale,
    {
      curve: readStartingCurve(model.startingCurve),
      own: ownHistory(model),
      poll,
      table,
      showUnfit,
    },
  );
}

/** A model the table lists from Darkbloom's capacity that this Mac's earnings outlook does not
 * (it never ran it, so it has no history of its own): the same chain as a listed model without a
 * forecast, from its starting curve at the load the table shows. null: no curve, or no Mac
 * taking its work (no load to read it at). */
export function capacityEstimate(
  c: {
    id: string;
    warm_providers: number;
    active_requests: number;
    queued_requests: number;
  },
  view: NetworkView | null,
  now: number,
  stale = false,
): NetworkEstimate | null {
  const curve = startingCurveFor(view?.startingCurves, c.id);
  if (!curve || !(c.warm_providers > 0)) return null;
  return networkEstimate(
    c.id,
    {
      observedAt: now,
      active: c.active_requests,
      queued: c.queued_requests,
      warm: c.warm_providers,
      pressure: (c.active_requests + c.queued_requests) / c.warm_providers,
      usualPressure: null,
      usualScope: null,
      usualDays: 0,
    },
    view,
    now,
    stale,
    { curve, showUnfit: true },
  );
}

/** The Historical demand view: where this Mac has no figure at the chosen demand (each model's
 * current demand, or one band), the same chain, read at that demand level. */
export function historyEstimate(
  model: EarningsOutlookModel,
  condition: string,
  view: NetworkView | null,
  now: number,
  stale = false,
  poll?: Poll,
  table?: ZoneTable,
): NetworkEstimate | null {
  if (outlookReading(model, condition, now, stale).rate != null) return null;
  const band = condition === 'current' ? null : demandBands[Number(condition)];
  return networkEstimate(
    model.model,
    readNetworkDemand(model.networkDemand),
    view,
    now,
    stale,
    {
      curve: readStartingCurve(model.startingCurve),
      own: ownHistory(model),
      poll,
      table,
      at: band ? { kind: 'band', pressure: band[0], high: band[1] } : null,
    },
  );
}

export type LevelRow = {
  who: 'like' | 'similar' | 'all';
  cls: string | null;
  from: 'network' | 'table' | 'poll';
  /** How its Macs were counted (the poll, the static table and network rows: loaded only, Andrew
   * Oct 6); null: not said (an older file). */
  method: 'loaded' | null;
  /** $/h per Mac per pressure bin; poll bins add their p25-p75. */
  bins: {
    low: number;
    high: number | null;
    usd: number;
    range: [number, number] | null;
  }[];
};
/** What the Network history box shows by demand level, from the same sources and in the same
 * order as the estimate: the card's class rows (the network view over the static table), else the
 * poll's loaded-only bins, for this class, then a similar one (scaled), then all Macs. null: none
 * for this model. */
export function levelRowFor(
  model: string,
  view: NetworkView | null,
  poll: Poll = MODEL_USD_RANGES,
  classRows?: ZoneTable,
): LevelRow | null {
  const ok = view?.status === 'ok' ? view : null;
  const cell = ok?.cell ?? null;
  const fromPoll = (who: 'like' | 'similar' | 'all'): LevelRow | null => {
    const rows = poll.models[model],
      edges = poll.edges;
    if (!rows || !edges) return null;
    let cls: string | null = who === 'like' ? cell : null,
      k = 1;
    if (who === 'similar') {
      const s = cell
        ? choose(
            cell,
            Object.keys(rows).filter(
              (c) => !c.startsWith('all') && rows[c].bins,
            ),
          )
        : null;
      if (!s || !cell || !modelOk(model, cell, s.cell)) return null;
      cls = s.cell;
      k = s.ratio;
    }
    const row = who === 'all' ? rows.all : cls ? rows[cls] : undefined;
    const bins = (row?.bins ?? []).flatMap((b, i) =>
      b && b.windows >= MIN_BIN_WINDOWS
        ? [
            {
              low: edges[i],
              high: edges[i + 1] ?? null,
              usd: b.mean * k,
              range: [b.low * k, b.high * k] as [number, number],
            },
          ]
        : [],
    );
    return bins.length
      ? { who, cls, from: 'poll', method: 'loaded', bins }
      : null;
  };
  const fromZones = (): LevelRow | null => {
    const table = classRows ?? viewZoneTable(ok);
    const zones = tableZones(model, cell, table);
    if ((zones.source !== 'class' && zones.source !== 'similar') || !zones.cell)
      return null;
    const row = table[zones.cell]?.models[shortKey(model)];
    const k =
      zones.source === 'similar' && zones.for
        ? standInRatio(zones.for, zones.cell)
        : 1;
    const bins = (row?.usd ?? []).flatMap((v, i) =>
      finite(v)
        ? [
            {
              low: PAY_ZONE_BIN_EDGES[i],
              high: PAY_ZONE_BIN_EDGES[i + 1] ?? null,
              usd: v * k,
              range: null,
            },
          ]
        : [],
    );
    const who = zones.source === 'similar' ? 'similar' : 'like';
    const network = zones.from === 'network';
    // A network row for a class none of whose Macs have it loaded: $0 bins, not shown. Nor one
    // the site still counts the older way (zoneTable leaves those out; Andrew, Oct 6).
    const vm = ok?.models.find((m) => m.id === model);
    if (
      network &&
      (zones.method === 'legacy' ||
        loadedShareFor(ok, zones.cell) === 0 ||
        (who === 'like' && !!ok && !!vm && noLoadedMacs(ok, vm)))
    )
      return null;
    return bins.length
      ? {
          who,
          cls: zones.cell,
          from: zones.from ?? 'table',
          method: network && zones.method !== 'loaded' ? null : 'loaded',
          bins,
        }
      : null;
  };
  const zone = fromZones();
  return (
    (zone?.who === 'like' ? zone : null) ??
    fromPoll('like') ??
    zone ??
    fromPoll('similar') ??
    fromPoll('all')
  );
}

/** 'Macs like yours with it loaded, Sep 30–Oct 3' for the box's heading line. */
export function levelRowText(r: LevelRow, poll?: Poll) {
  const who =
    r.who === 'like'
      ? `${classLabel(r.cls)} Macs`
      : r.who === 'similar'
        ? `Similar ${classLabel(r.cls)} Macs (scaled to this Mac)`
        : 'All Macs on the network';
  const when =
    r.from === 'network'
      ? ZONE_SPAN
      : r.from === 'poll'
        ? period(poll)
        : PAY_ZONE_TABLE_RANGE;
  return `${who}${LOADED_WORDS}, ${when}, list price`;
}

type Money = (usd: number) => string;
type Num = (n: number | null | undefined, digits?: number) => string;

const shortDate = (at: number) =>
  new Date(at * 1000).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
  });
const two = (n: number) =>
  n.toLocaleString('en-US', { maximumFractionDigits: 2 });
/** '0.75–1', '2+' (requests per warm Mac). */
const span = ([low, high]: [number, number | null]) =>
  high == null ? `${two(low)}+` : `${two(low)}–${two(high)}`;
/** Under a cent an hour reads 'under $0.01' rather than '$0.00–$0.00034', which looks broken. */
const TINY_USD = 0.01;
const tiny = (money: Money) => `under ${money(TINY_USD)}`;
const about = (usd: number, money: Money) =>
  usd < TINY_USD ? tiny(money) : `about ${money(usd)}`;
/** A figure whose hours mostly earned $0 (`rarely`): its average, never a range that would
 * leave it out ('rarely earns: most hours $0, under $0.01/hr on average'). */
const rarelyText = (usd: number, money: Money) =>
  `rarely earns: most hours $0, ${about(usd, money)}/hr on average`;
/** '$0.029', or a range '$0.013–$0.036' (one figure when both ends read the same). */
const rangeOf = (p: NetworkEstimatePay, money: Money) => {
  const [a, b] = p.range ?? [p.usd ?? 0, p.usd ?? 0];
  if (Math.max(a, b) < TINY_USD) return tiny(money);
  return money(a) === money(b) ? money(a) : `${money(a)}–${money(b)}`;
};
const amount = (p: NetworkEstimatePay, money: Money) =>
  p.usd != null && !byLevel(p) ? money(p.usd) : rangeOf(p, money);
/** Whose Macs, always the class actually used: 'M5 Pro 48 GB Macs', 'similar M4 Pro 48 GB Macs',
 * 'M5 Pro Macs of any memory'. */
const macs = (p: NetworkEstimatePay) =>
  p.source === 'fallback' && p.cls
    ? `${chipOf(p.cls)} Macs of any memory`
    : p.who === 'all'
      ? 'Macs on the network'
      : `${p.source === 'stand-in' || p.source === 'similar-poll' || p.who === 'similar' ? 'similar ' : ''}${classLabel(p.cls)} Macs`;
const cap = (s: string) => s[0].toUpperCase() + s.slice(1);
const period = (poll?: Poll) => (poll ?? MODEL_USD_RANGES).period;
/** A figure read at a demand level (Andrew, Oct 3), not an average over all of them. */
export const byLevel = (p: NetworkEstimatePay) =>
  p.source === 'class-bin' ||
  p.source === 'similar-bin' ||
  p.source === 'poll-bin';
const FLAT: PaySource[] = [
  'class',
  'class-poll',
  'stand-in',
  'fallback',
  'similar-poll',
  'all-poll',
  'thin-poll',
];
const AVERAGE = 'average over all demand levels';
/** How a figure's Macs were counted, as words after whose Macs they are (Andrew, Oct 3). Every
 * figure shown counts only Macs with the model loaded (Andrew, Oct 6): the site's older 'legacy'
 * figures are never used, so there is no other wording. */
const LOADED_WORDS = ' with it loaded';
/** The network view's 7-day averages: only when the file says how they were counted. */
const flatWords = (p: NetworkEstimatePay) =>
  p.method == null ? '' : LOADED_WORDS;
/** "last 7 days", or "since Oct 25" when the pay epoch cut the average short. */
const weekWords = (p: NetworkEstimatePay) =>
  p.since ? `since ${sinceDay(p.since)}` : 'last 7 days';
/** The detail's sentence on how the Macs were counted ('' when not said). */
const countedText = (p: NetworkEstimatePay) =>
  p.method === 'loaded'
    ? ' Only Macs with it loaded count; their time with no requests counts as $0.'
    : '';
/** Said first when Macs like yours have none loaded and the figure is from elsewhere. */
export const NONE_LOADED = 'No Macs like yours have this model loaded';
/** Where a by-level figure was read: 'at today’s demand (1.1 per warm Mac)'. */
function atText(p: NetworkEstimatePay) {
  const at = p.at;
  if (!at) return '';
  const near =
    p.nearest && p.bin
      ? `; nearest level with data: ${span(p.bin)}`
      : p.between
        ? `; between demand levels with data, ${span(p.between[0])} and ${span(p.between[1])}`
        : '';
  return at.kind === 'band'
    ? `at ${span([at.pressure, at.high])} load/warm${near ? ` (${near.slice(2)})` : ''}`
    : at.kind === 'now'
      ? `at today’s demand (${at.pressure === 0 ? 'none right now' : `${two(at.pressure)} per warm Mac`}${near})`
      : `at the usual demand for this time (${two(at.pressure)} per warm Mac${near})`;
}
/** Which data a by-level figure comes from. */
const levelPeriod = (p: NetworkEstimatePay, poll?: Poll) =>
  p.from === 'network'
    ? ZONE_SPAN
    : p.from === 'poll'
      ? period(poll)
      : PAY_ZONE_TABLE_RANGE;
const whoShort = (p: NetworkEstimatePay) =>
  p.who === 'like' ? 'Macs like yours' : macs(p);
/** Darkbloom's network-wide scale (StartingCurve.scale): every class, idle Macs included. */
export const SCALE_WHO =
  'all Macs on the network, from the tokens Darkbloom says it served (any class)';
/** A starting curve's Macs: 'Macs like yours', and ' (few Macs so far)' when thin. */
const curveWho = (p: NetworkEstimatePay) =>
  `Macs like yours${p.thin ? ' (few Macs so far)' : ''}`;

/** The rate slot: '~$0.029', or a range '$0.013–$0.036'; null: no $ figure. */
export function networkRateText(e: NetworkEstimate | null, money: Money) {
  if (!e?.pay) return null;
  const p = e.pay;
  if (p.rarely && p.usd != null)
    return p.usd < TINY_USD ? tiny(money) : `~${money(p.usd)}`;
  if (byLevel(p)) {
    const r = rangeOf(p, money);
    return r.includes('–') || r === tiny(money) ? r : `~${money(p.usd ?? 0)}`;
  }
  if (p.usd != null && p.usd < TINY_USD) return tiny(money);
  return p.usd != null ? `~${money(p.usd)}` : amount(p, money);
}

/** The Where the work is row's Next hr figure ('short', one cell), its range or value ('text')
 * and where it comes from ('from'). The app's own "Rough estimate" (badgeText: other classes, all
 * Macs, thin bins) reads as a range with no "≈" and no purple, from "other Macs (rough)", not
 * as one figure from "Macs like yours": Qwen 3.5 35B A3B read "≈18¢/h" on an M5 Pro from the
 * Oct 1-20 all-Macs poll (Oct 23). `own`: this Mac's forecast $/h (it wins); `none`: the cell
 * for no figure. */
export function nextHourCell(
  own: number | null,
  e: NetworkEstimate | null,
  money: Money,
  none: string,
) {
  const pay = own == null ? e?.pay : null;
  const text = own != null ? money(own) : (networkRateText(e, money) ?? none);
  const rough = !!pay?.rough && (pay.source !== 'curve' || !!pay.scale);
  if (rough)
    return {
      text,
      // '7¢–22¢' -> '7–22¢/h'; '~12¢' -> '~12¢/h'; 'under 1¢' -> 'under 1¢/h'.
      short: text.includes('¢') ? `${text.replace(/¢(?=–)/, '')}/h` : text,
      from: 'other Macs (rough)',
    };
  const range = pay?.range;
  const point = own ?? pay?.usd ?? (range ? (range[0] + range[1]) / 2 : null);
  return {
    text,
    short: point != null && (own != null || pay) ? `${approx(money(point))}/h` : none,
    from: own != null ? 'your Mac' : pay ? 'Macs like yours' : '',
  };
}

/** Where the figure comes from, for the badge line ('Macs like yours with it loaded, at today’s
 * demand (1.1 per warm Mac), Sep 30–Oct 3'). */
export function sourceText(p: NetworkEstimatePay, poll?: Poll) {
  if (byLevel(p))
    return `${whoShort(p)}${LOADED_WORDS}, ${atText(p)}, ${levelPeriod(p, poll)}`;
  const flat = FLAT.includes(p.source) ? `, ${AVERAGE}` : '';
  switch (p.source) {
    case 'class':
      return `Macs like yours${flatWords(p)}, ${weekWords(p)}${flat}`;
    case 'class-poll':
      return `Macs like yours, ${period(poll)}${flat}`;
    case 'stand-in':
    case 'fallback':
      return `${macs(p)}${flatWords(p)}, ${weekWords(p)}${flat}`;
    case 'similar-poll':
      return `${macs(p)}, ${period(poll)}${flat}`;
    case 'all-poll':
      return `all Macs on the network, ${period(poll)}${flat}`;
    case 'thin-poll':
      return `a few Macs on the network, ${period(poll)}${flat}`;
    case 'curve':
      return p.scale ? SCALE_WHO : curveWho(p);
    case 'own-old':
      return p.asOf != null
        ? `this Mac’s older paid hours, last ${shortDate(p.asOf)}`
        : 'this Mac’s older paid hours';
    default:
      return '';
  }
}

/** The badge: 'Network estimate', 'Starting estimate' for BloomGauge's starting curves, or
 * 'Rough estimate' for other weaker sources. */
export const badgeText = (p: NetworkEstimatePay) =>
  p.source === 'curve' && !p.scale
    ? 'Starting estimate'
    : p.rough
      ? 'Rough estimate'
      : 'Network estimate';

/** The selected model's status line: 'Network estimate from Macs like yours …, not this Mac’s
 * forecast' ('history' in Historical demand and the History tab). */
export function estimateLabel(
  p: NetworkEstimatePay,
  opts: { history?: boolean; poll?: Poll } = {},
) {
  return `${badgeText(p)} from ${sourceText(p, opts.poll)}, not this Mac’s ${opts.history ? 'history' : 'forecast'}`;
}

/** The card's line: 'Macs like yours with it loaded, at today’s demand (1.1 per warm Mac): about
 * $0.05/hr'; a flat figure says it's an average over all demand levels. */
export function networkPayLine(
  p: NetworkEstimatePay,
  money: Money,
  poll?: Poll,
) {
  if (byLevel(p))
    return `${cap(whoShort(p))}${LOADED_WORDS}, ${atText(p)}: ${p.rarely ? rarelyText(p.usd ?? 0, money) : `${about(p.usd ?? 0, money)}/hr`}`;
  if (p.source === 'curve' && p.scale)
    return `All Macs on the network (any class), at this load: ${rangeOf(p, money)}/hr`;
  if (p.source === 'curve')
    return `Macs like yours at this load${p.thin ? ' (few Macs so far)' : ''}: ${p.rarely && p.usd != null ? rarelyText(p.usd, money) : `${rangeOf(p, money)}/hr`}`;
  const flat = FLAT.includes(p.source) ? `, ${AVERAGE}` : '';
  const words =
    p.source === 'class-poll' || p.source === 'similar-poll'
      ? ''
      : flatWords(p);
  const who =
    p.source === 'class' || p.source === 'class-poll'
      ? `Macs like yours${words}${flat}`
      : p.source === 'stand-in' || p.source === 'similar-poll'
        ? `Estimated from ${macs(p)}${words}${flat}`
        : p.source === 'fallback'
          ? `${cap(macs(p))}${words}${flat}`
          : cap(sourceText(p, poll));
  return `${who}: ${p.usd != null ? 'about ' : ''}${amount(p, money)}/hr`;
}

/** The selected model's longer $ sentence. */
export function networkPayDetail(
  p: NetworkEstimatePay,
  name: string,
  money: Money,
  num: Num,
  poll?: Poll,
) {
  const first = p.noneLoaded ? `${NONE_LOADED}. ` : '';
  return first + payDetail(p, name, money, num, poll);
}

function payDetail(
  p: NetworkEstimatePay,
  name: string,
  money: Money,
  num: Num,
  poll?: Poll,
) {
  const a = amount(p, money);
  const avg = ` That is an average over all demand levels: there are no figures by demand level for ${name} yet.`;
  if (byLevel(p)) {
    const few = p.at
      ? ` There were too few readings ${p.at.kind === 'band' ? `at ${span([p.at.pressure, p.at.high])}` : `at ${two(p.at.pressure)}`}`
      : '';
    const near =
      p.nearest && p.at
        ? `${few}, so this is the nearest level with data.`
        : p.between && p.at
          ? `${few}, so this is read between the demand levels with data on either side (${span(p.between[0])} and ${span(p.between[1])}).`
          : '';
    const range = p.rarely
      ? 'most 10-minute windows paid $0'
      : p.source === 'poll-bin'
        ? `the middle half of 10-minute windows ${rangeOf(p, money)}`
        : `nearby demand levels ${rangeOf(p, money)}`;
    const whose = `${cap(macs(p))} with ${name} loaded`;
    const counted =
      ' Only Macs with it loaded count; their time with no requests counts as $0.';
    return `${whose} made ${about(p.usd ?? 0, money)} per hour each${p.rarely ? ' on average' : ''} when network demand was ${span(p.bin ?? [p.at?.pressure ?? 0, p.at?.high ?? null])} requests per warm Mac (${levelPeriod(p, poll)}; ${range}).${near}${counted} List price, request pay only.${p.who === 'similar' ? ' Scaled to this Mac’s memory speed.' : ''}${p.who === 'all' ? ' Macs differ a lot by chip and memory, so this is only a rough guide.' : ''}`;
  }
  const polled = (who: string) =>
    `${cap(who)} running ${name} alone made ${a} per hour each (the middle half of 10-minute windows in Darkbloom’s public numbers, ${period(poll)}, about ${num(p.macs, 1)} Macs, ${num(p.windows)} windows), at list price, request pay only.`;
  switch (p.source) {
    case 'class':
    case 'stand-in':
    case 'fallback':
      return `${cap(macs(p))} running ${name} alone made an estimated ${a} per hour each ${p.since ? weekWords(p) : 'over the last 7 days'} (${p.hours} hours of network data), at list price${p.source === 'stand-in' ? ', scaled to this Mac’s memory speed and shown as a range' : ''}.${countedText(p)}${avg}`;
    case 'class-poll':
      return `${polled(macs(p))}${avg}`;
    case 'similar-poll':
      return `${polled(macs(p))} Scaled to this Mac’s memory speed.${avg}`;
    case 'all-poll':
      return `${polled('all Macs')} Macs differ a lot by chip and memory, so this is only a rough guide.${avg}`;
    case 'thin-poll':
      return `Only about ${num(p.macs, 1)} Macs ran ${name} alone in Darkbloom’s public numbers, ${period(poll)} (${num(p.windows)} windows): ${a} per hour each, at list price. Too few Macs for a reliable figure.`;
    case 'curve':
      if (p.scale)
        return `All Macs with ${name} loaded, any class, made about ${rangeOf(p, money)} per hour each at this load, from the tokens Darkbloom says it served${p.macs != null ? ` (about ${num(p.macs)} Mac${p.macs === 1 ? '' : 's'} loaded at a time${p.days ? `, ${num(p.days)} day${p.days === 1 ? '' : 's'}` : ''})` : ''} at list price. Idle Macs and slow ones are in it, so this is only a rough guide. It is not from this Mac’s own work on ${name}.`;
      return `BloomGauge’s starting estimate for ${name} at this load: ${p.rarely && p.usd != null ? rarelyText(p.usd, money) : `${rangeOf(p, money)} per warm hour`}, from Macs like yours in Darkbloom’s public numbers${p.macs != null ? `, about ${num(p.macs)} Mac${p.macs === 1 ? '' : 's'} at a time${p.days ? ` over ${num(p.days)} day${p.days === 1 ? '' : 's'}` : ''}` : ''}.${p.thin ? ' Few Macs so far, so the range is wide.' : ''}${p.beyond ? ' This demand level is outside what those Macs saw, so the range is wider.' : ''} It is not from this Mac’s own work on ${name}.`;
    case 'own-old': {
      const mid = p.range ? (p.range[0] + p.range[1]) / 2 : null;
      return `This Mac earned about ${mid == null ? '—' : money(mid)} per warm hour on ${name} over ${num(p.hours, 1)} ${p.exact ? 'complete' : 'warm'} hours${p.asOf != null ? `, the latest on ${shortDate(p.asOf)}` : ''}. Demand and pay may have changed since, so the range is wide.`;
    }
    default:
      return '';
  }
}

/** A demand level: 'none' at 0, 'under 0.01' for a trickle, else two decimals. */
const level = (n: number, num: Num) =>
  n === 0 ? 'none' : n < 0.005 ? 'under 0.01' : num(n, 2);

/** 'Network demand now 1.03 per warm Mac, usually 0.19' (short, for the model's card). */
export function networkDemandLine(d: NetworkEstimateDemand, num: Num) {
  const now =
    d.now == null
      ? 'Network demand now unknown'
      : d.now === 0
        ? 'Network demand now: none'
        : `Network demand now ${level(d.now, num)} per warm Mac`;
  return d.usual == null ? now : `${now}, usually ${level(d.usual, num)}`;
}

/** The selected model's longer demand sentences. */
export function networkDemandDetail(
  d: NetworkEstimateDemand,
  num: Num,
  weekend: boolean,
) {
  const parts: string[] = [];
  if (d.now != null) {
    const counts =
      d.active != null && d.warm != null
        ? ` (${num(d.active, 0)} active, ${num(d.queued ?? 0, 0)} queued, ${num(d.warm, 0)} warm Macs)`
        : '';
    parts.push(
      d.now === 0
        ? `Network demand now: none${counts}.`
        : `Network demand now: ${level(d.now, num)} requests waiting or running per warm Mac${counts}.`,
    );
  } else parts.push('Network demand now: no fresh reading.');
  if (d.usual != null)
    parts.push(
      d.usualBasis === 'daytype_hour'
        ? `Usually ${level(d.usual, num)} at this hour (7-day median).`
        : d.usualBasis === 'all_hours'
          ? `Usually ${level(d.usual, num)} across all hours (last 30 days).`
          : `Usually ${level(d.usual, num)} at this hour (7-day median).`,
    );
  return parts.join(' ');
}

/** List price caveats apply to network and poll figures, not to this Mac's own or the curve. */
export const listPriced = (p: NetworkEstimatePay) =>
  p.source !== 'curve' && p.source !== 'own-old';

export const CANT_RUN = 'Can’t run on this Mac';
/** Nothing applies: no figure of this Mac's, its class's, a similar class's or the network's. */
export const NO_ESTIMATE = 'No public pay data for Macs like this yet';
/** Why an estimate has no $ figure, for its status line. */
export const noPayText = (e: Pick<NetworkEstimate, 'noPay'>) =>
  e.noPay === 'no-fit'
    ? CANT_RUN
    : e.noPay === 'none-loaded'
      ? NONE_LOADED
      : NO_ESTIMATE;
