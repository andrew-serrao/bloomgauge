// Pay zones for the Model demand card (components/dashboard/demand-glance.tsx): for each model,
// the demand per warm Mac at which it pays well, so a user can see at a glance whether a model's
// demand is in a state to earn, and whether BloomGauge's Manager is deciding sensibly. The card
// is information only: the Manager decides, nothing here suggests a switch.
//
// Demand is pressure: (active + queued) requests per warm Mac serving the model, the number the
// Manager's lanes use. Zones compare a model's pay with a yardstick ("typical") in steps
// (ZoneSteps; Fair / Good / Great from the pressure where it pays >= steps x typical).
// The card's yardstick (cardYardstick; Andrew, Oct 7: "vs an ideal 'good' earnings rate across
// all models", not vs Gemma alone; BK Main's levels): this Mac's own warm hours over the last 7
// days, whatever model it served (collector.mac_reference), the same for every row, the home
// model's and the class rows' too:
//   Fair  from the pressure where it pays >= p50 of those hours (its usual hour)
//   Good  ... >= p75 (a good hour: better than 3 in 4)
//   Great ... >= p90 (a top hour)
// Without 24 such hours, as before beta 56: what Gemma usually pays (this Mac's own, else its
// class's; referenceTypical) at 0.5x / 1x / 2x, class rows against their class's typical gemma.
// Sources, in order (zonesFor):
//   1. own: this Mac's calibrated pay curve (pay_calibration R3: the $ estimate the Manager's
//      lanes read through rate(); GET /api/optimizer?view=zones payCurves), when it has at least
//      MIN_OWN_PERIODS steady half-hours. Typical: referenceTypical below.
//   2. class: what Macs of this Mac's class earned at each demand level, from this Mac's class or,
//      when the table has no row for it, a stand-in class (lib/similar-class.ts, BK Strategy Lab's
//      rule, Oct 2: 'similar', labelled "Estimated from ... Macs (no public data yet for ...)"; its
//      $/h scaled by memory bandwidth and shown as a range). Typical = the class's typical gemma
//      $/h. Per class x model row, either the hosted network view's up to ZONE_DAYS days (B44 metric 5, GET ...?view=zones
//      classZones; zoneTable below) or BK Strategy Lab's Oct 1-Oct 20 table (lib/pay-zone-table.ts),
//      whichever has more usable bins (a tie goes to the network); never bins of both in one row.
//      A network row the site still counts the older way (method 'legacy': Macs offering the model
//      without it loaded counted too) is never used (Andrew, Oct 3 and Oct 6: earnings figures
//      count only Macs with the model loaded); the table's row, or the next source, stands.
//   2b. chip (1.61): where this Mac's class has no row from the network for the model, the
//      network view's row for the same chip at any memory size (classZones.chip, the file's
//      "chip|all" row; chipRows): before the starting curve, a stand-in class's row and generic
//      zones, and instead of a static table row it matches or beats (the file's zones, ZONE_SPAN, over
//      the Oct 1-Oct 20 table; a network row of the class itself always stands). Memory size
//      moves pay (it differs from the exact class by a median 34%, 2-81% where both exist,
//      evidence A9), so it is drawn gray, labelled "Same chip, any memory", never named best by
//      the sentence and never the card's first row while another row has a firm estimate
//      (verdict, topRows).
//   3. starting: BloomGauge's starting curve for this Mac (shared-priors.json via GET ...?view=zones
//      startingCurves; b52, Andrew Oct 3: use the starting estimates wherever a Mac has little
//      history of its own), zones from it as from an own curve. Only this Mac's own class's
//      curve, never one that rarely pays (Strategy Lab, Oct 3: an all-hardware curve is fitted
//      mostly on Max and Ultra Macs and would overstate a smaller Mac). Not 'thin', it comes
//      before a stand-in class's row; thin, only where there'd be generic zones or none.
//      Labelled "starting estimate".
//   4. generic: conservative zones for a few models (GENERIC below).
//   5. none: the bar without zones and "not enough data to say what pays".
// The row's $/h follows the same split (rowEstimate): own zones show this Mac's curve at the demand
// it would see; class zones show the class row's mean $/h in the pressure bin ("Macs like yours").
// The two bases differ: source 1 compares with this Mac's own recent gemma pay at settled
// prices ($0.0845/h on Andrew's Mac, Oct 1), source 2 with the class's median gemma $/h per
// Mac at list price, idle windows counted as 0 ($0.057 for M5 Pro 48 GB). So a model's zones
// can move when it gains enough history here to switch from 2 to 1.
// Zones never extend past the highest pressure with data (`top`): data above ~1.5 is thin.
import {
  PAY_ZONE_BIN_EDGES,
  PAY_ZONE_TABLE,
  PAY_ZONE_TABLE_RANGE,
  type ZoneTableRow,
} from './pay-zone-table';
import type { StartingCurve } from './network-estimate';
import type { Expected } from './expected-pay';
import {
  cellName as classCellName,
  choose,
  modelOk,
  rangeText,
  ratio as standInRatio,
  type StandIn,
} from './similar-class';

export type Zone = 'quiet' | 'fair' | 'good' | 'great';
export type ZoneSource =
  | 'own'
  | 'class'
  | 'similar'
  | 'chip'
  | 'starting'
  | 'generic'
  | 'none';
export type Zones = {
  /** steady: pays about the same at any demand (gemma on Ultras), shown without zones. */
  kind: 'zones' | 'steady' | 'none';
  fair: number | null;
  good: number | null;
  great: number | null;
  /** The highest pressure with data; zones stop there. null: no limit known. */
  top: number | null;
  source: ZoneSource;
  /** The hardware class whose table row was used ('M5 Pro|48'). */
  cell: string | null;
  /** For a stand-in ('similar'): this Mac's own class, which has no row yet. */
  for?: string | null;
  /** For class zones, where the row's numbers come from: the hosted network view's zones (ZONE_SPAN)
   * or the Oct 1-Oct 20 table. */
  from?: 'network' | 'table';
  /** A network row's count (the site's zones_method, Oct 3): 'loaded', only Macs with the model
   * loaded; 'legacy', the older figures that also counted Macs offering it without it loaded.
   * Absent: not said (an older backend or file). The static table counts only loaded Macs. */
  method?: ZoneMethod;
  /** Starting zones (always this Mac's class's curve): from few Macs so far. */
  exact?: boolean;
  thin?: boolean;
  /** Starting zones from Darkbloom's network-wide scale (any class), not this class's curve. */
  scale?: boolean;
  /** Hours of data behind the zones: a class row's ten-minute windows / 6, or this Mac's own
   * curve's warm hours. Absent: not known (an older file or backend). */
  hours?: number;
  /** Set by zonesFor on zones that never reach Fair, when that can't be called low pay
   * (Andrew, Oct 13): 'thin', under THIN_HOURS of data (or a starting estimate from few Macs);
   * 'own', this Mac earned at least Fair on the model. The row then reads "Not enough data". */
  unsure?: 'thin' | 'own';
  /** Class, stand-in and same-chip zones: each demand bin's mean $/h per Mac (PAY_ZONE_BIN_EDGES;
   * null: no usable bin there), so the bar can say which parts have no data (zoneGaps). */
  usd?: (number | null)[];
  /** The same bins' ten-minute windows, when the row is from the network view (the reasons:
   * "Only 9 of 12 readings"); absent for the static table, which doesn't keep them. */
  windows?: number[];
  /** This Mac's own zones only: past `top`, where this Mac has not run the model, the zones of
   * Macs like it (this class's row, else its chip's) up to where they have data, drawn faded
   * (Andrew, Oct 28). Display only: thresholdText and the zone word stay on this Mac's own. */
  beyond?: { zone: Zone; from: number; to: number }[];
  /** The class those zones came from ('M5 Pro|48', or the chip's). */
  beyondCell?: string | null;
};
export type ZoneMethod = 'loaded' | 'legacy';
const isZoneMethod = (v: unknown): v is ZoneMethod =>
  v === 'loaded' || v === 'legacy';
/** Class rows by hardware class, in lib/pay-zone-table.ts's shape (PAY_ZONE_TABLE, or zoneTable's
 * mix with the network view). */
export type ZoneTable = Record<
  string,
  {
    typical: number;
    /** Where the class's typical gemma $/h comes from (zoneTable). */
    typicalFrom?: 'network' | 'table';
    /** The network yardstick's count (gemma_typical_method), when said. */
    typicalMethod?: ZoneMethod;
    models: Record<
      string,
      ZoneTableRow & {
        from?: 'network' | 'table';
        method?: ZoneMethod;
        /** A network row's ten-minute windows per bin. */
        windows?: number[];
      }
    >;
  }
>;
export type PayCurve = {
  level: number;
  exponent: number;
  factor: number;
  hours: number;
  periods: number;
  minPressure: number | null;
  maxPressure: number | null;
};
export type PayCurves = {
  saturation: number;
  floor: number;
  models: Record<string, PayCurve>;
  /** What this Mac was paid over the last 3 hours against what the curves said (native/
   * pay_calibration.py recent): `ratio` at most 1 (what the switch rules use), `ring` up to 1.5
   * (what the rings use; absent from an older backend); null: too little recent pay to say. */
  recent?: { ratio: number; ring?: number; hours: number } | null;
  /** Small-request waves on this Mac's class (native/wave_check.py, collector waves_view): the
   * model this Mac serves, whether it is in one, and the factor of each model in one. A model the
   * Mac is not serving is priced by its own factor while the serving model is in a wave
   * (scaleEstimate). Absent from an older backend: estimates read as before. */
  waves?: PayWaves | null;
};
export type PayWaves = {
  serving: string | null;
  servingOn: boolean;
  models: Record<string, number>;
};

/** Fair / Good / Great as multiples of the yardstick ("typical", the Good level). */
export type ZoneSteps = { fair: number; good: number; great: number };
/** Gemma's usual pay: half of it, it, twice it (the static table's rule). */
export const DEFAULT_STEPS: ZoneSteps = { fair: 0.5, good: 1, great: 2 };

/** Steady half-hours a curve needs before its own zones are shown (demand_curves.OWN_RANGE_PERIODS). */
export const MIN_OWN_PERIODS = 8;
/** "Runs like this usually last ~25 min" (BK Strategy Lab, Oct 1: 19-28 min; nemotron ~51). */
export const TYPICAL_RUN_MINUTES: Record<string, number> = { nemotron: 50 };
export const DEFAULT_RUN_MINUTES = 25;

const NONE: Zones = {
  kind: 'none',
  fair: null,
  good: null,
  great: null,
  top: null,
  source: 'none',
  cell: null,
};
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

/** The short names BK Strategy Lab's table uses (strategylab/payzones.py SHORT). */
const SHORT: Record<string, string> = {
  'gemma-4-26b-qat-4bit': 'gemma',
  'gpt-oss-20b': 'gpt-oss',
  'EigenLabs/Qwen3.8-27B-4bit-mtp': 'qwen3.8',
  'qwen3.5-35b-a3b': 'qwen3.5-35b',
  'Qwen3.5-9B': 'qwen3.5-9b',
  'nvidia-nemotron-3.5-lightning': 'nemotron',
  'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'qwen3.6',
  'ternary-bonsai-2-27b': 'bonsai',
  // The 9B is its own family: 'bonsai' would lend it the 27B's pay rows and live data.
  'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit': 'bonsai-9b',
  'mimo-v2.6-flash-mopd': 'mimo',
  // Own families: 'nemotron' would lend Super the 48 GB Lightning's pay rows. No table row yet.
  'nvidia-nemotron-3.5-super': 'nemotron-super',
  'glm-5.3-flash': 'glm',
  'gemma-4-26b-8bit': 'gemma-8bit',
};
export const shortKey = (model: string) => SHORT[model] ?? model;
export const runMinutes = (model: string) =>
  TYPICAL_RUN_MINUTES[shortKey(model)] ?? DEFAULT_RUN_MINUTES;

/** BK Strategy Lab's generic zones for a class with no table row (deliberately conservative). */
function generic(model: string, cell: string | null): Zones {
  const key = shortKey(model);
  const zones = (good: number, great: number | null): Zones => ({
    kind: 'zones',
    fair: good / 2,
    good,
    great,
    top: 1.5,
    source: 'generic',
    cell: null,
  });
  if (key === 'gemma') return zones(0.25, null);
  if (key === 'qwen3.5-35b' || (key === 'qwen3.8' && /^M5\b/.test(cell ?? '')))
    return zones(0.5, 1);
  if (key === 'qwen3.6') return zones(0.5, null);
  if (key === 'gpt-oss') {
    const [chip, memory] = (cell ?? '').split('|');
    if (
      Number(memory) <= 32 ||
      chip.endsWith(' Pro') ||
      /^M[12] Max$/.test(chip)
    )
      return zones(0.25, null);
  }
  return NONE;
}

/** The table row for this class, else its stand-in among the table's classes
 * (lib/similar-class.ts choose: BK Strategy Lab's rule and never-pairs; none for <= 24 GB).
 * tableZones also takes the stand-in's row for a model this class's row lacks. */
export function classRow(
  cell: string | null,
  table: ZoneTable = PAY_ZONE_TABLE,
): { cell: string; exact: boolean; standIn?: StandIn } | null {
  if (!cell) return null;
  if (Object.hasOwn(table, cell)) return { cell, exact: true };
  const standIn = choose(cell, Object.keys(table));
  return standIn ? { cell: standIn.cell, exact: false, standIn } : null;
}

/** `against`: the card's yardstick when it is this Mac's own hours (cardYardstick): the row's zones
 * are rebuilt from its bins against it (zoneRow), so a class row reads against the same $/h as
 * this Mac's own curves and its "Macs like yours: about $X/h" figure (a stand-in's bins scaled to
 * this Mac as that figure is). Without it: against the class's typical gemma, as built. */
export function tableZones(
  model: string,
  cell: string | null,
  table: ZoneTable = PAY_ZONE_TABLE,
  against: { typical: number; steps: ZoneSteps } | null = null,
  chip: ChipRows | null = null,
  usual: number | null = null,
): Zones {
  let found = classRow(cell, table);
  let row =
    found && (found.exact || modelOk(model, cell, found.cell))
      ? table[found.cell].models[shortKey(model)]
      : undefined;
  // The same chip at any memory size (chipRows): for a class with no row from the network for
  // this model, before a stand-in class's row and generic zones; it also replaces a static table
  // row with no more usable bins than it has (the file's zones over the Oct 1-Oct 20 table).
  const chipRow = chip?.models[shortKey(model)];
  if (
    chip &&
    chipRow &&
    (!found?.exact ||
      !row ||
      (row.from !== 'network' && binCount(chipRow.usd) >= binCount(row.usd)))
  ) {
    const zones = chipZones(chip, chipRow, cell, table, against, usual);
    if (zones) return zones;
  }
  if (found?.exact && !row) {
    // This class has a row but none for this model: its stand-in's, labelled for the model.
    const standIn = choose(cell, Object.keys(table));
    const other =
      standIn && modelOk(model, cell, standIn.cell)
        ? table[standIn.cell].models[shortKey(model)]
        : undefined;
    if (standIn && other) {
      found = { cell: standIn.cell, exact: false, standIn };
      row = other;
    }
  }
  if (!found || !row) return generic(model, cell);
  const k = !found.exact && cell ? standInRatio(cell, found.cell) : 1;
  const rebuilt =
    against && finite(against.typical) && against.typical > 0 && k > 0
      ? zoneRow(row.usd, against.typical / k, against.steps)
      : null;
  const r = rebuilt ?? row;
  return {
    kind: r.steady ? 'steady' : 'zones',
    fair: r.fair,
    good: r.good,
    great: r.great,
    top: r.top,
    source: found.exact ? 'class' : 'similar',
    cell: found.cell,
    ...(found.exact ? {} : { for: cell }),
    from: row.from ?? 'table',
    ...(row.method ? { method: row.method } : {}),
    ...(finite(row.hours) ? { hours: row.hours } : {}),
    usd: r.usd,
    ...(row.windows ? { windows: row.windows } : {}),
  };
}

/** Zones from the same-chip row, as a class row's are built (zoneRow): against the card's own
 * yardstick when it has one (`against`), else this Mac's class's typical gemma $/h, else `usual`
 * (the card's Gemma reference: a class the table has no entry for); null when none is known (the
 * chip's bins can't be read against anything). Never scaled: the memory size is the only thing
 * that differs. */
function chipZones(
  chip: ChipRows,
  row: ChipRow,
  cell: string | null,
  table: ZoneTable,
  against: { typical: number; steps: ZoneSteps } | null,
  usual: number | null,
): Zones | null {
  const own = cell && Object.hasOwn(table, cell) ? table[cell].typical : null;
  const typical =
    against && against.typical > 0
      ? against.typical
      : (own ?? (finite(usual) && usual > 0 ? usual : null));
  if (!finite(typical) || typical <= 0) return null;
  const r = zoneRow(row.usd, typical, against?.steps ?? DEFAULT_STEPS);
  if (!r) return null;
  return {
    kind: r.steady ? 'steady' : 'zones',
    fair: r.fair,
    good: r.good,
    great: r.great,
    top: r.top,
    source: 'chip',
    cell: chip.cell,
    for: cell,
    from: 'network',
    ...(row.method ? { method: row.method } : {}),
    hours: row.hours,
    usd: r.usd,
    windows: row.windows,
  };
}

// -- Class rows from the hosted network view (B44 metric 5) ----------------------------------

/** A bin counts with at least this many ten-minute windows (the static table's rule). */
export const MIN_BIN_WINDOWS = 12;
/** Days of zones the hosted file carries: the newest 31 (the site's ZONE_DAYS, Oct 16; before, the
 * hourly range of 7). The file does not say how many days it holds yet, and the site began keeping
 * the days on Oct 16 (31 of them from about Nov 8), so wording says "up to". */
export const ZONE_DAYS = 31;
/** The class zones' period inside a sentence. */
export const ZONE_SPAN = `up to ${ZONE_DAYS} days`;
/** Network rows compare with the site's median ten-minute gemma $/h for the class (`gemma_typical`,
 * network_view.WINDOW_TYPICAL_FIELD; from the Oct 2 01:00 UTC build) once it stands on this many
 * windows (48 hours); otherwise with the static table's gemma_typical_usd_h, on the same ten-minute
 * basis as the bins (Strategy Lab, Oct 1: never the median of hourly means, 5-75% higher). */
export const LIVE_TYPICAL_MIN_WINDOWS = 48 * 6;
const LIVE_CLASS = /^M\d{1,2}( (Pro|Max|Ultra))?\|\d+$/;
const LIVE_CHIP_CLASS = /^M\d{1,2}( (Pro|Max|Ultra))?\|all$/;

/** One model's bins as the backend sends them: [ten-minute windows, mean $/h]. */
export type LiveBins = [number, number | null][];

/** The chip's `|all` row (network_view.class_zones `chip`, 1.61): the same chip across memory
 * sizes, for the same-chip fallback ("Same chip, any memory"). Never one of `classes`, so
 * zoneTable and every class row are as they were. */
export type LiveChipZones = {
  /** 'M5 Pro|all'. */
  cell: string;
  models: Record<string, LiveBins>;
  methods?: Record<string, ZoneMethod>;
};

/** GET /api/optimizer?view=zones classZones (network_view.class_zones): for each class of this
 * Mac's chip, each model's pressure bins (PAY_ZONE_BIN_EDGES) as [ten-minute windows, mean $/h
 * per Mac at list price, idle Macs counted as 0; null: no data or no list price] over the hosted
 * file's zone days (ZONE_SPAN; 7 before Oct 16), and the class's median ten-minute gemma $/h over
 * its last 7 days with the windows behind it (null and 0 until the site publishes it).
 * methods / typicalMethod: how the rows' and the yardstick's Macs were counted (the site's
 * zones_method / gemma_typical_method, Oct 3); empty / null when not said. `chip`: the chip|all
 * row, when the file has one. `tokens` (when the site publishes them): the same rows by demand per
 * Mac (edges: WORTH_EDGES), each priced at its model's own prompt tokens; the class rows above price
 * every request at the network's prompt size, which underprices input-heavy models such as Qwen 9B
 * (Oct 27). */
export type LiveZones = {
  generatedAt: number | null;
  tokens?: {
    edges: number[];
    classes: Record<string, Record<string, LiveBins>>;
    chip?: Record<string, LiveBins>;
  };
  classes: Record<
    string,
    {
      typical: number | null;
      typicalWindows: number;
      models: Record<string, LiveBins>;
      methods?: Record<string, ZoneMethod>;
      typicalMethod?: ZoneMethod | null;
    }
  >;
  chip?: LiveChipZones;
};

/** A model's bins read defensively: null unless it has one bin per edge; a malformed bin is empty. */
function readBins(bins: unknown): LiveBins | null {
  if (!Array.isArray(bins) || bins.length !== PAY_ZONE_BIN_EDGES.length)
    return null;
  return bins.map((b): [number, number | null] =>
    Array.isArray(b) && finite(b[0]) && b[0] >= 0
      ? [b[0], finite(b[1]) && b[1] >= 0 ? b[1] : null]
      : [0, null],
  );
}

/** The `models` / `methods` pair of a class row or the chip row, read defensively. */
function readRows(value: Record<string, unknown>) {
  const models: Record<string, LiveBins> = {};
  if (record(value.models))
    for (const [model, raw] of Object.entries(value.models)) {
      const bins = readBins(raw);
      if (bins) models[model] = bins;
    }
  const methods: Record<string, ZoneMethod> = {};
  if (record(value.methods))
    for (const [model, m] of Object.entries(value.methods))
      if (Object.hasOwn(models, model) && isZoneMethod(m)) methods[model] = m;
  return { models, methods };
}

/** classZones `tokens` read defensively, as the class rows; absent when it has no row. */
function readTokens(value: unknown): Pick<LiveZones, 'tokens'> {
  if (!record(value) || !Array.isArray(value.edges)) return {};
  const edges = value.edges.filter(finite);
  if (edges.length !== PAY_ZONE_BIN_EDGES.length) return {};
  const classes: Record<string, Record<string, LiveBins>> = {};
  if (record(value.classes))
    for (const [cell, models] of Object.entries(value.classes))
      if (LIVE_CLASS.test(cell) && record(models)) {
        const rows = readRows({ models }).models;
        if (Object.keys(rows).length) classes[cell] = rows;
      }
  const chip = record(value.chip) ? readRows({ models: value.chip }).models : {};
  if (!Object.keys(classes).length && !Object.keys(chip).length) return {};
  return {
    tokens: {
      edges,
      classes,
      ...(Object.keys(chip).length ? { chip } : {}),
    },
  };
}

/** classZones read defensively: a malformed class or row is left out, a malformed bin is empty. */
export function readLiveZones(value: unknown): LiveZones | null {
  if (!record(value) || !record(value.classes)) return null;
  const classes: LiveZones['classes'] = {};
  for (const [cell, c] of Object.entries(value.classes)) {
    if (!LIVE_CLASS.test(cell) || !record(c) || !record(c.models)) continue;
    const { models, methods } = readRows(c);
    classes[cell] = {
      typical: finite(c.typical) && c.typical > 0 ? c.typical : null,
      typicalWindows:
        finite(c.typicalWindows) && c.typicalWindows >= 0
          ? c.typicalWindows
          : 0,
      models,
      ...(Object.keys(methods).length ? { methods } : {}),
      ...(isZoneMethod(c.typicalMethod)
        ? { typicalMethod: c.typicalMethod }
        : {}),
    };
  }
  const out: LiveZones = {
    generatedAt: finite(value.generatedAt) ? value.generatedAt : null,
    ...readTokens(value.tokens),
    classes,
  };
  const chip = value.chip;
  if (
    record(chip) &&
    typeof chip.cell === 'string' &&
    LIVE_CHIP_CLASS.test(chip.cell) &&
    record(chip.models)
  ) {
    const { models, methods } = readRows(chip);
    if (Object.keys(models).length)
      out.chip = {
        cell: chip.cell,
        models,
        ...(Object.keys(methods).length ? { methods } : {}),
      };
  }
  return out;
}

/** Each bin's mean $/h where it has >= MIN_BIN_WINDOWS windows and a figure, else null. */
export const usableBins = (bins: [number, number | null][]) =>
  bins.map(([windows, usd]) =>
    windows >= MIN_BIN_WINDOWS && usd != null ? usd : null,
  );
const binCount = (usd: (number | null)[]) => usd.filter(finite).length;
/** Hours of data behind a row's bins: all their ten-minute windows / 6 (as tools/pay-zone-table.mjs). */
export const binHours = (bins: [number, number | null][]) =>
  Math.round((bins.reduce((sum, [w]) => sum + w, 0) / 6) * 10) / 10;

/** The lowest bin edge from which the mean pays >= k x typical and stays so in every higher bin
 * with data; null: never (tools/pay-zone-table.mjs threshold, strategylab/payzones.py). */
export function zoneThreshold(
  usd: (number | null)[],
  typical: number,
  k: number,
): number | null {
  const bins = usd.flatMap((v, i) =>
    finite(v) ? [[PAY_ZONE_BIN_EDGES[i], v] as const] : [],
  );
  for (let j = 0; j < bins.length; j++)
    if (bins.slice(j).every(([, v]) => v >= k * typical)) return bins[j][0];
  return null;
}

/** A class row from its bin means, by the static table's rules (tools/pay-zone-table.mjs row):
 * fair / good / great at 0.5x / 1x / 2x typical, top = the upper edge of the highest bin with data
 * (null: the open last bin), steady when >= 3 bins all pay 0.85-1.25x typical. null: no bins. */
export function zoneRow(
  usd: (number | null)[],
  typical: number,
  steps: ZoneSteps = DEFAULT_STEPS,
): ZoneTableRow | null {
  const withData = usd.flatMap((v, i) => (finite(v) ? [[i, v] as const] : []));
  if (!withData.length || !(typical > 0)) return null;
  const last = withData[withData.length - 1][0];
  const top = PAY_ZONE_BIN_EDGES[last + 1] ?? null;
  const steady =
    withData.length >= 3 &&
    withData.every(([, v]) => v >= 0.85 * typical && v <= 1.25 * typical);
  return {
    fair: zoneThreshold(usd, typical, steps.fair),
    good: zoneThreshold(usd, typical, steps.good),
    great: zoneThreshold(usd, typical, steps.great),
    top,
    usd: usd.map((v) => (finite(v) ? Math.round(v * 1e5) / 1e5 : null)),
    ...(steady ? { steady: true } : {}),
  };
}

/** The class rows the card uses: the static table, with the network view's rows where they have
 * at least as many usable bins as the static row (BK Strategy Lab, Oct 1) and are not the site's
 * older count (method 'legacy'). Earnings figures count only Macs with the model loaded (Andrew,
 * Oct 3; Oct 6, after a 'legacy' Qwen 3.5 9B row read ~$0.19/hr, 10x Gemma), so a 'legacy'
 * network row is never used, not even where the table has no row: the model then falls to the
 * next source (a similar class, the poll, a starting curve, or none). A row takes over once the
 * site counts it the loaded way. Per class x model it is
 * all or nothing: the whole row from one source, never bins of both, and a static row is kept as
 * it is. Network rows compare with the class's gemma yardstick, also its `typical`: the static
 * table's gemma_typical_usd_h, or the site's median ten-minute gemma $/h once it is published and
 * stands on LIVE_TYPICAL_MIN_WINDOWS. A class with no yardstick (not in the static table and no
 * such median) is left out, so the card keeps the static table's nearest memory size. No network
 * view: the static table. */
export function zoneTable(
  live: LiveZones | null,
  base: ZoneTable = PAY_ZONE_TABLE,
): ZoneTable {
  if (!live) return base;
  const out: ZoneTable = { ...base };
  for (const [cell, c] of Object.entries(live.classes)) {
    const fixed = base[cell];
    const liveTypical =
      c.typical != null && c.typicalWindows >= LIVE_TYPICAL_MIN_WINDOWS
        ? c.typical
        : null;
    const typical = liveTypical ?? fixed?.typical ?? null;
    if (typical == null) continue;
    const liveRows = new Map<string, (number | null)[]>();
    const liveMethods = new Map<string, ZoneMethod | undefined>();
    const liveHours = new Map<string, number>();
    const liveWindows = new Map<string, number[]>();
    for (const [model, bins] of Object.entries(c.models)) {
      const usd = usableBins(bins);
      const key = shortKey(model);
      if (binCount(usd) > binCount(liveRows.get(key) ?? [])) {
        liveRows.set(key, usd);
        liveMethods.set(key, c.methods?.[model]);
        liveHours.set(key, binHours(bins));
        liveWindows.set(
          key,
          bins.map(([windows]) => windows),
        );
      }
    }
    const models: ZoneTable[string]['models'] = {};
    for (const key of new Set([
      ...Object.keys(fixed?.models ?? {}),
      ...liveRows.keys(),
    ])) {
      const fixedRow = fixed?.models[key];
      const usd = liveRows.get(key);
      const n = usd ? binCount(usd) : 0;
      const method = liveMethods.get(key);
      const row =
        usd &&
        n > 0 &&
        n >= (fixedRow ? binCount(fixedRow.usd) : 0) &&
        method !== 'legacy'
          ? zoneRow(usd, typical)
          : null;
      if (row)
        models[key] = {
          ...row,
          from: 'network',
          ...(method ? { method } : {}),
          hours: liveHours.get(key) ?? 0,
          windows: liveWindows.get(key) ?? [],
        };
      else if (fixedRow) models[key] = { ...fixedRow, from: 'table' };
    }
    out[cell] = {
      typical,
      typicalFrom: liveTypical == null ? 'table' : 'network',
      ...(liveTypical != null && c.typicalMethod
        ? { typicalMethod: c.typicalMethod }
        : {}),
      models,
    };
  }
  return out;
}

/** One model's same-chip row: each bin's usable mean $/h (usableBins), its windows and hours. */
export type ChipRow = {
  usd: (number | null)[];
  windows: number[];
  hours: number;
  method?: ZoneMethod;
};
/** The network view's same-chip rows (classZones.chip) by short model key, for tableZones. */
export type ChipRows = { cell: string; models: Record<string, ChipRow> };

const chipOf = (cell: string) => cell.split('|')[0];
/** 'M5 Pro' from 'M5 Pro|all'. */
export const chipName = (cell: string | null) => (cell ?? '').split('|')[0];

/** The same-chip fallback (1.61): this Mac's chip across memory sizes, from the hosted file's
 * "chip|all" rows, read like a class row's bins (usable from MIN_BIN_WINDOWS windows). A row the
 * site counts the older way (method 'legacy') is never used, as for a class (Andrew, Oct 6). null:
 * no chip block, not this Mac's chip, or no usable row. */
export function chipRows(
  live: LiveZones | null | undefined,
  cell: string | null,
): ChipRows | null {
  const chip = live?.chip;
  if (!chip || !cell || chipOf(chip.cell) !== chipOf(cell)) return null;
  const models: ChipRows['models'] = {};
  for (const [model, bins] of Object.entries(chip.models)) {
    const method = chip.methods?.[model];
    if (method === 'legacy') continue;
    const usd = usableBins(bins);
    const n = binCount(usd);
    const key = shortKey(model);
    if (!n || n <= binCount(models[key]?.usd ?? [])) continue;
    models[key] = {
      usd,
      windows: bins.map(([windows]) => windows),
      hours: binHours(bins),
      ...(method ? { method } : {}),
    };
  }
  return Object.keys(models).length ? { cell: chip.cell, models } : null;
}

/** Predicted steady $/warm-hour on this Mac at pressure p (pay_calibration.rate). */
export function curvePay(curve: PayCurve, curves: PayCurves, p: number) {
  return (
    curve.level *
    (Math.min(Math.max(0, p), curves.saturation) + curves.floor) **
      curve.exponent
  );
}

/** What this Mac is predicted to earn per warm hour on a model at the demand it would see now:
 * R3's calibrated curve (pay_calibration.rate, the one $ estimate the Manager's lanes read; the
 * same curve this Mac's own zones come from) at the pressure per warm Mac when it already serves
 * the model, else at load / (warm + 1), the pressure once it joins (demand_curves.current_pressure).
 * Only for zones that come from that curve: a class table's zones are pressures where Macs of the
 * class earned 0.5x / 1x / 2x gemma's pay, with no $/h at other pressures, and this Mac's curve for
 * a model it has run little could contradict them. null: no such zones, curve or reading. */
export function estimateNow(
  zones: Zones,
  curve: PayCurve | undefined,
  curves: PayCurves | null,
  reading: {
    serving: boolean;
    pressure: number | null;
    load: number | null;
    warm: number | null;
  } | null,
): number | null {
  if (zones.source !== 'own') return null;
  if (!curve || !curves || !reading || !finite(curve.level)) return null;
  const p = readingPressure(reading);
  if (!finite(p) || p < 0) return null;
  const usd = curvePay(curve, curves, p);
  return finite(usd) ? usd : null;
}

/** The pressure a row is priced at: the model's own when this Mac serves it, else the pressure
 * once it joins (load / (warm + 1)). */
function readingPressure(reading: {
  serving: boolean;
  pressure: number | null;
  load: number | null;
  warm: number | null;
}): number | null {
  if (reading.serving) return reading.pressure;
  return finite(reading.load) && finite(reading.warm) && reading.warm >= 0
    ? reading.load / (reading.warm + 1)
    : null;
}

/** What Macs of this Mac's class (or the nearest memory size) earned per hour on a model, from the
 * class row's pressure bin that holds `pressure` (`table`: zoneTable's rows, the network view's
 * zones or BK Strategy Lab's Oct 1-Oct 20 poll; list prices, idle Macs counted as 0). null:
 * the zones aren't from a class row, or that bin has under 12 windows (no figure, e.g. above
 * `top`). */
export function classPayAt(
  model: string,
  zones: Zones,
  pressure: number | null,
  table: ZoneTable = PAY_ZONE_TABLE,
): number | null {
  if ((zones.source !== 'class' && zones.source !== 'similar') || !zones.cell)
    return null;
  return classBinAt(model, zones.cell, pressure, table);
}

/** The class row's bin at `pressure` for a model, whatever zones the row came from (null: no row,
 * or under 12 windows in that bin). */
export function classBinAt(
  model: string,
  cell: string | null,
  pressure: number | null,
  table: ZoneTable = PAY_ZONE_TABLE,
): number | null {
  if (!cell || !finite(pressure) || pressure < 0) return null;
  const usd = table[cell]?.models[shortKey(model)]?.usd;
  if (!Array.isArray(usd)) return null;
  let bin = 0;
  PAY_ZONE_BIN_EDGES.forEach((edge, i) => {
    if (pressure >= edge) bin = i;
  });
  const value = usd[bin];
  return finite(value) ? value : null;
}

/** How far above Macs like yours a candidate's own curve may claim to pay (native/pay_now.py
 * SCALE_MAX, the most R3 trusts of this Mac against its class). */
export const OWN_CLASS_MAX = 2;

/** A row's $/h and whose it is: this Mac's, the class's, or a stand-in class's (scaled to this
 * Mac by memory bandwidth; shown as a range). */
export type PayEstimate = {
  usd: number;
  basis: 'own' | 'class' | 'similar' | 'chip' | 'starting';
  cell: string | null;
  /** Set when `usd` was scaled by the recent ratio (scaleEstimate): the factor, not 1. */
  ratio?: number;
  /** 'starting' (always this Mac's class's curve): from few Macs so far. */
  exact?: boolean;
  thin?: boolean;
  /** 'starting' from Darkbloom's network-wide scale (any class): a rough guide, never first. */
  scale?: boolean;
  /** The expected pay behind `usd` (native/expected_pay.py): set where the figure is the next
   * hour's, not a curve read at a load. */
  expected?: Pick<
    Expected,
    'low' | 'high' | 'mid' | 'scored' | 'label' | 'tier' | 'bandHours'
  > &
    Partial<Pick<Expected, 'paid' | 'ownWeight' | 'macs'>>;
};
/** One $/h per row, on the same basis as its zones: this Mac's own curve for own zones; the class
 * table's bin for table zones (a different basis, so the text says so); nothing otherwise. Never
 * both: this Mac's curve for a model it has run little could contradict the table's zones. */
export function rowEstimate(
  model: string,
  zones: Zones,
  curve: PayCurve | undefined,
  curves: PayCurves | null,
  reading: Parameters<typeof estimateNow>[3],
  table: ZoneTable = PAY_ZONE_TABLE,
  starting?: StartingCurve | null,
  /** This Mac's class (`view.cell`): given, a model this Mac is not serving that is priced from
   * its own curve is held to OWN_CLASS_MAX times what Macs like yours earn on it at that load,
   * and gets no figure where no class row covers it (native/pay_now.py compare, `bound`). */
  boundCell?: string | null,
): PayEstimate | null {
  if (zones.source === 'starting') {
    // The starting curve at the demand this Mac would see, as an own curve is read.
    const usd = starting
      ? estimateNow(
          { ...zones, source: 'own' },
          asPayCurve(starting),
          STARTING_CURVES,
          reading,
        )
      : null;
    return usd == null
      ? null
      : {
          usd,
          basis: 'starting',
          cell: null,
          exact: starting!.sameHardware,
          thin: starting!.thin,
          ...(starting!.scale === 'network' ? { scale: true } : {}),
        };
  }
  if (zones.source === 'chip') {
    // The same chip's bin at this demand: a rough figure, said so (estimateText).
    const p = reading?.pressure;
    const bin = finite(p) && p >= 0 ? zones.usd?.[binAt(p)] : null;
    return finite(bin) ? { usd: bin, basis: 'chip', cell: zones.cell } : null;
  }
  const own = estimateNow(zones, curve, curves, reading);
  if (own != null) {
    if (boundCell === undefined || !reading || reading.serving)
      return { usd: own, basis: 'own', cell: null };
    // A curve from a few busy hours can read far above what Macs like yours earn on the model
    // (GPT-OSS at 10 cents an hour where those Macs earn under 2, Oct 21).
    const class_ = classBinAt(
      model,
      boundCell,
      readingPressure(reading),
      table,
    );
    return class_ !== null && class_ > 0
      ? {
          usd: Math.min(own, OWN_CLASS_MAX * class_),
          basis: 'own',
          cell: null,
        }
      : null;
  }
  const usd = classPayAt(model, zones, reading?.pressure ?? null, table);
  if (usd == null) return null;
  return zones.source === 'similar'
    ? {
        usd: zones.for ? usd * standInRatio(zones.for, zones.cell!) : usd,
        basis: 'similar',
        cell: zones.cell,
      }
    : { usd, basis: 'class', cell: zones.cell };
}

/** The ratio the estimates that mean "now" are scaled by (native/pay_calibration.py ring_ratio,
 * RECENT_RATIO_MIN to RECENT_RATIO_MAX): what this Mac was paid over the last 3 hours against what
 * its estimate said. 1 when the server sent none. A quiet market lowers the figures and a rich one
 * raises them, up to 1.5 times; the Manager's switch rules only ever lower (their `ratio`). An
 * older backend sends only that lowering `ratio`, which is used then. */
export const RECENT_RATIO_MIN = 0.1;
export const RECENT_RATIO_MAX = 1.5;
export function recentRatio(curves: PayCurves | null | undefined): number {
  const recent = curves?.recent;
  const r = finite(recent?.ring) ? recent.ring : recent?.ratio;
  return finite(r) && r > 0
    ? Math.min(RECENT_RATIO_MAX, Math.max(RECENT_RATIO_MIN, r))
    : 1;
}

/** payCurves.waves as sent, or null: a factor outside 0.05..1 or a non-string model is left out. */
export function readWaves(v: unknown): PayWaves | null {
  if (!record(v) || !record(v.models)) return null;
  const models: Record<string, number> = {};
  for (const [m, f] of Object.entries(v.models))
    if (finite(f) && f >= WAVE_FACTOR_MIN && f <= 1) models[m] = f;
  return {
    serving: typeof v.serving === 'string' ? v.serving : null,
    servingOn: v.servingOn === true,
    models,
  };
}

/** wave_check.FACTOR_MIN: the lowest a wave scales a figure. */
export const WAVE_FACTOR_MIN = 0.05;

/** What a "now" estimate of `model` is scaled by (native/wave_check.py other_scale, with the
 * rings' ratio): the recent ratio for the model this Mac serves (or when no model is named);
 * for another model the ratio, never above its own wave factor, and its own factor instead when
 * the serving model is in a wave and this Mac is paid under its estimate (the shortfall is the
 * serving model's on this class, not this Mac's). */
export function estimateScale(
  curves: PayCurves | null | undefined,
  model?: string | null,
): number {
  const ratio = recentRatio(curves);
  const waves = curves?.waves;
  if (!waves || !model) return ratio;
  const own = waves.models[model] ?? 1;
  // The serving model: never above its own wave factor while it is in one (wave_check.serving_scale).
  if (model === waves.serving) return waves.servingOn ? Math.min(ratio, own) : ratio;
  if (ratio < 1 && waves.servingOn) return own;
  return own < 1 ? Math.min(ratio, own) : ratio;
}

/** An estimate for "now" (the rings, Load now, Pays now) scaled by the recent ratio, or for a model
 * this Mac is not serving by estimateScale. Never for a reading in the past: the chart's lines
 * price each saved load as it was. */
export function scaleEstimate(
  e: PayEstimate | null,
  curves: PayCurves | null | undefined,
  model?: string | null,
): PayEstimate | null {
  const ratio = estimateScale(curves, model);
  return e && ratio !== 1 ? { ...e, usd: e.usd * ratio, ratio } : e;
}

/** "Right now each load pays about 20% of usual, and the rings include that." when the recent
 * ratio is well under 1 (0.8 or less), or "about 130% of usual" when it is well over (1.25 or
 * more), else null. The one sentence the Overview adds when its estimates run off the curve. */
export function recentRatioText(
  curves: PayCurves | null | undefined,
): string | null {
  const ratio = recentRatio(curves);
  return ratio <= 0.8 || ratio >= 1.25
    ? `Right now each load pays about ${Math.round(ratio * 100)}% of usual, and the rings include that.`
    : null;
}

/** This Mac's last hour of paid jobs, split by tiny ones (native/tiny_jobs.py): jobs that paid
 * $0.000002 or less, like the 1-token calls of Oct 23. `on`: at least 20 jobs and 30% tiny. */
export type TinyJobs = {
  jobs: number;
  tiny: number;
  share: number;
  on: boolean;
  /** Base rewards paid in the same hour (not jobs), in dollars; 0 from an older backend. */
  baseUsd: number;
};

/** The bin a demand level falls in (PAY_ZONE_BIN_EDGES). */
const binAt = (p: number) =>
  PAY_ZONE_BIN_EDGES.reduce((bin, edge, i) => (p >= edge ? i : bin), 0);

/** "about $0.03/h at this load" (this Mac), "Macs like yours: about $0.018/h at this load",
 * "estimated from M4 Max 64 GB Macs: about $0.05–0.14/h at this load" (a stand-in's, scaled,
 * as a range), "Same chip, any memory: about $0.014/h at this load" (rough). */
export function estimateText(
  e: PayEstimate,
  money: (usd: number) => string,
  cellName: (cell: string) => string,
) {
  if (e.expected) {
    const range = `${money(e.expected.low)} to ${money(e.expected.high)}`;
    const span = e.expected.bandHours ?? 1;
    return span > 1
      ? `${e.expected.label}: about ${money(e.usd)}/h now (${range} in most ${span}-hour stretches)`
      : `${e.expected.label}: about ${money(e.usd)}/h over the next hour (${range})`;
  }
  const pay = `about ${money(e.usd)}/h at this load`;
  return e.basis === 'own'
    ? pay
    : e.basis === 'class'
      ? `Macs like yours: ${pay}`
      : e.basis === 'chip'
        ? `${CHIP_LABEL}: ${pay}`
        : e.basis === 'starting'
          ? `${startingWho(e)}: ${pay}`
          : `estimated from ${cellName(e.cell!)} Macs: ${rangeText(e.usd, money)}/h at this load`;
}

/** What the same-chip fallback is called wherever it shows (1.61). */
export const CHIP_LABEL = 'Same chip, any memory';

/** "Starting estimate from Macs like yours", "(few Macs so far)". */
export const startingWho = (z: { thin?: boolean; scale?: boolean }) =>
  z.scale
    ? 'Rough estimate from all Macs on the network'
    : `Starting estimate from Macs like yours${z.thin ? ' (few Macs so far)' : ''}`;

/** The lowest pressure at which the curve pays `usd`, or null if it never does within `top`. */
export function curvePressureFor(
  curve: PayCurve,
  curves: PayCurves,
  usd: number,
  top: number,
): number | null {
  if (!(curve.level > 0) || !(usd > 0)) return null;
  if (curve.exponent <= 0) return curve.level >= usd ? 0 : null;
  const p = (usd / curve.level) ** (1 / curve.exponent) - curves.floor;
  if (p <= 0) return 0;
  return p <= Math.min(top, curves.saturation) ? p : null;
}

/** Zones from this Mac's own calibrated curve, or null when it has too little history. */
export function ownZones(
  curve: PayCurve | undefined,
  curves: PayCurves | null,
  typical: number | null,
  steps: ZoneSteps = DEFAULT_STEPS,
): Zones | null {
  if (!curve || !curves || !finite(typical) || typical <= 0) return null;
  if (curve.periods < MIN_OWN_PERIODS || !finite(curve.level)) return null;
  const top = finite(curve.maxPressure) ? curve.maxPressure : curves.saturation;
  const at = (k: number) => curvePressureFor(curve, curves, k * typical, top);
  return {
    kind: 'zones',
    fair: at(steps.fair),
    good: at(steps.good),
    great: at(steps.great),
    top,
    source: 'own',
    cell: null,
  };
}

/** A starting curve read like a pay curve: list-price $/warm hour = level * (min(p, 2) + 0.01)
 * ** exponent (demand_curves' saturation and floor). */
export const STARTING_CURVES: PayCurves = {
  saturation: 2,
  floor: 0.01,
  models: {},
};
const asPayCurve = (c: StartingCurve): PayCurve => ({
  level: c.level,
  exponent: c.exponent,
  factor: 1,
  hours: 0,
  periods: 0,
  minPressure: c.span?.[0] ?? null,
  maxPressure: c.span?.[1] ?? null,
});

/** Zones from this class's starting curve, as from an own curve (they stop at the top of the
 * demand it was measured at, else where it saturates). null: no curve, not this class's (an
 * all-hardware curve is never used), one that rarely pays, or no typical $/h. */
export function startingZones(
  curve: StartingCurve | null | undefined,
  typical: number | null,
  steps: ZoneSteps = DEFAULT_STEPS,
): Zones | null {
  if (!curve || (!curve.sameHardware && curve.scale !== 'network')) return null;
  if (curve.paysRarely) return null;
  if (!finite(typical) || typical <= 0 || !finite(curve.level)) return null;
  const c = asPayCurve(curve);
  const top = c.maxPressure ?? STARTING_CURVES.saturation;
  const at = (k: number) =>
    curvePressureFor(c, STARTING_CURVES, k * typical, top);
  return {
    kind: 'zones',
    fair: at(steps.fair),
    good: at(steps.good),
    great: at(steps.great),
    top,
    source: 'starting',
    cell: null,
    exact: curve.sameHardware,
    thin: curve.thin,
    ...(curve.scale === 'network' ? { scale: true } : {}),
  };
}

/** Source order: this Mac's own curve, its class's row (`table`: zoneTable's mix of the network
 * view and the static table; PAY_ZONE_TABLE by default), the same chip's row at any memory size
 * (`chip`: chipRows; where the class has no row from the network), BloomGauge's starting curve
 * (`starting`: this Mac's class's only and never one that rarely pays; not thin, before a stand-in
 * class's row; thin, only instead of generic zones or none), generic, none. */
export function zonesFor(
  model: string,
  {
    curves,
    typical,
    cell,
    table = PAY_ZONE_TABLE,
    chip = null,
    starting,
    steps = DEFAULT_STEPS,
    classRows = 'class',
  }: {
    curves: PayCurves | null;
    typical: number | null;
    cell: string | null;
    table?: ZoneTable;
    /** The same chip's rows (chipRows), the fallback for a class with no row of its own. */
    chip?: ChipRows | null;
    /** This Mac's starting curve for a model (GET ...?view=zones startingCurves). */
    starting?: (model: string) => StartingCurve | null;
    /** Fair / Good / Great as multiples of `typical` (cardYardstick). */
    steps?: ZoneSteps;
    /** What class rows compare with: their class's typical gemma ('class', as built) or
     * `typical` in `steps` too ('typical': the card's yardstick is this Mac's own hours). */
    classRows?: 'class' | 'typical';
  },
): Zones {
  return unsureLowPay(
    pickZones(model, {
      curves,
      typical,
      cell,
      table,
      chip,
      starting,
      steps,
      classRows,
    }),
    curves?.models[model],
    curves,
    typical,
    steps,
  );
}

function pickZones(
  model: string,
  {
    curves,
    typical,
    cell,
    table,
    chip,
    starting,
    steps,
    classRows,
  }: Required<Omit<Parameters<typeof zonesFor>[1], 'starting'>> & {
    starting?: (model: string) => StartingCurve | null;
  },
): Zones {
  const own = ownZones(curves?.models[model], curves, typical, steps);
  if (own) {
    // Past the highest load this Mac has run the model at, Macs like it may have run it.
    if (own.kind !== 'zones' || own.top == null || !(own.top < BAR_MAX))
      return own;
    const c = tableZones(
      model,
      cell,
      table,
      classRows === 'typical' && finite(typical) ? { typical, steps } : null,
      chip,
      typical,
    );
    if (c.source !== 'class' && c.source !== 'chip') return own;
    const from = own.top;
    const beyond = zoneSegments(c)
      .filter((z) => z.to > from)
      .map((z) => ({ zone: z.zone, from: Math.max(z.from, from), to: z.to }));
    return beyond.length ? { ...own, beyond, beyondCell: c.cell } : own;
  }
  const t = tableZones(
    model,
    cell,
    table,
    classRows === 'typical' && finite(typical) ? { typical, steps } : null,
    chip,
    typical,
  );
  if (t.source === 'class' || t.source === 'chip' || !starting) return t;
  const zones = startingZones(starting(model), typical, steps);
  if (!zones) return t;
  return t.source === 'similar' && zones.thin ? t : zones;
}

/** Hours of data a zone row needs before the card calls a model "Low pay" (Andrew, Oct 13:
 * Qwen 3.6 35B read "Low pay" on 1-2 Macs' data while it earned well on his Mac). */
export const THIN_HOURS = 30;

/** Zones that never reach Fair, marked `unsure` when that isn't evidence of low pay: this Mac's own
 * curve for the model pays at least Fair at the highest Load it ran at ('own'), or the zones stand
 * on under THIN_HOURS of data or a starting estimate from few Macs ('thin'). Other zones as they
 * are. */
export function unsureLowPay(
  zones: Zones,
  curve: PayCurve | undefined,
  curves: PayCurves | null,
  typical: number | null,
  steps: ZoneSteps = DEFAULT_STEPS,
): Zones {
  if (!lowPay(zones)) return zones;
  if (
    curve &&
    curves &&
    curve.periods > 0 &&
    finite(curve.level) &&
    finite(typical) &&
    typical > 0
  ) {
    const top = finite(curve.maxPressure)
      ? curve.maxPressure
      : curves.saturation;
    if (curvePay(curve, curves, top) >= steps.fair * typical)
      return { ...zones, unsure: 'own' };
  }
  const hours =
    zones.source === 'own' ? (curve?.hours ?? null) : (zones.hours ?? null);
  return (finite(hours) && hours < THIN_HOURS) ||
    (zones.source === 'starting' && zones.thin)
    ? { ...zones, unsure: 'thin' }
    : zones;
}

export const zoneRank: Record<Zone, number> = {
  quiet: 0,
  fair: 1,
  good: 2,
  great: 3,
};

/** The zone a pressure is in, 'steady', or null (no zones, or above the data). */
export function zoneAt(
  p: number | null | undefined,
  zones: Zones,
): Zone | 'steady' | null {
  if (zones.kind === 'steady') return 'steady';
  if (zones.kind === 'none' || !finite(p) || p < 0) return null;
  const at = (t: number | null) => t != null && p >= t;
  if (at(zones.great)) return 'great';
  if (at(zones.good)) return 'good';
  if (at(zones.fair)) return 'fair';
  // Above the data a model that never reached Fair can't be called quiet with confidence.
  if (zones.top != null && p > zones.top && zones.fair == null) return null;
  return 'quiet';
}

/** Leaving a zone needs demand below this share of its threshold (entering needs the threshold),
 * so a model sitting on the line doesn't flip between zones every reading. */
export const LEAVE_FACTOR = 0.9;

/** The zone with hysteresis, walking the readings oldest first (the chart's buckets, then the
 * reading now): a zone is entered at its threshold and left only below LEAVE_FACTOR x it.
 * minutes: how long the model has been in this zone or better since it entered it (a missing
 * reading starts over). */
export function stableZone(
  points: { at: number; pressure: number | null }[],
  zones: Zones,
  bucketSeconds: number,
): { zone: Zone | 'steady' | null; minutes: number | null } {
  if (zones.kind === 'steady') return { zone: 'steady', minutes: null };
  let state: Zone | null = null;
  // entered[k]: when the state last rose to rank >= k (k = 1 fair, 2 good, 3 great).
  const entered: (number | null)[] = [null, null, null, null];
  const lower = (z: Zone) => (z === 'quiet' ? null : zones[z]);
  for (const p of points) {
    const raw = zoneAt(p.pressure, zones);
    if (raw == null || raw === 'steady') {
      state = null;
      entered.fill(null);
      continue;
    }
    let next: Zone = raw;
    if (state != null && zoneRank[raw] < zoneRank[state]) {
      // Falling: hold each zone until demand is below 0.9x its threshold.
      next = state;
      while (next !== 'quiet' && zoneRank[next] > zoneRank[raw]) {
        const t = lower(next);
        if (t != null && p.pressure! >= LEAVE_FACTOR * t) break;
        next = (['quiet', 'fair', 'good', 'great'] as const)[
          zoneRank[next] - 1
        ];
      }
    }
    const from = state == null ? 0 : zoneRank[state];
    for (let k = 1; k <= 3; k++) {
      if (zoneRank[next] >= k && (state == null || from < k)) entered[k] = p.at;
      if (zoneRank[next] < k) entered[k] = null;
    }
    state = next;
  }
  if (state == null) return { zone: null, minutes: null };
  const k = zoneRank[state];
  const since = k > 0 ? entered[k] : null;
  const last = points[points.length - 1].at;
  return {
    zone: state,
    minutes:
      since == null ? null : Math.round((last - since + bucketSeconds) / 60),
  };
}

export type GemmaReference = {
  hours: number;
  usdPerHour: number | null;
  p25: number | null;
  p75: number | null;
};

/** Gemma's usual pay: what the card's zones compared with before beta 56, and still do until this
 * Mac has 24 warm hours of its own (cardYardstick). ("typical"; BK Strategy Lab, Oct 1): this
 * Mac's own recent gemma $/h (median of its last-72-h hours with >= 30 ready minutes, once there are >= 24 of them;
 * collector.gemma_reference), else its class's typical gemma, never the class median for a Mac
 * with its own history. This is not the Manager's evidence bar (excursions.home_rate: the
 * time-weighted mean of the last 72 h of whatever is home, >= 4 ready hours; $0.080 vs this
 * $0.0845 on Andrew's Mac, Oct 1); that bar is used only with a backend too old to send the
 * reference (`reference` undefined). */
export function referenceTypical({
  reference,
  cell,
  managerBar,
  table = PAY_ZONE_TABLE,
}: {
  /** undefined: an older backend; null or too few hours: no own history. */
  reference: GemmaReference | null | undefined;
  cell: string | null;
  managerBar: number | null;
  /** The class rows the zones use (zoneTable): their class's typical gemma $/h. */
  table?: ZoneTable;
}): {
  usdPerHour: number | null;
  basis: 'own' | 'class' | 'manager' | null;
  p25: number | null;
  p75: number | null;
} {
  if (reference?.usdPerHour != null && reference.usdPerHour > 0)
    return {
      usdPerHour: reference.usdPerHour,
      basis: 'own',
      p25: reference.p25,
      p75: reference.p75,
    };
  if (reference === undefined && managerBar != null && managerBar > 0)
    return { usdPerHour: managerBar, basis: 'manager', p25: null, p75: null };
  const found = classRow(cell, table);
  return found
    ? {
        usdPerHour: table[found.cell].typical,
        basis: 'class',
        p25: null,
        p75: null,
      }
    : { usdPerHour: null, basis: null, p25: null, p75: null };
}

/** This Mac's own warm hours across all models (collector.mac_reference, GET ...?view=zones
 * macReference): percentiles of its paid credits per warm clock hour (>= 30 minutes with a model
 * loaded and ready, base rewards left out, zero-pay hours counted) over the last 7 days; null
 * with fewer than 24 such hours. */
export type MacReference = {
  hours: number;
  p50: number | null;
  p75: number | null;
  p90: number | null;
};
/** Warm hours the card needs before it compares with this Mac's own hours
 * (collector.REFERENCE_MIN_HOURS). */
export const MAC_REFERENCE_MIN_HOURS = 24;

/** Fair / Good / Great in $/h, each above the one before. */
export type LevelSet = { fair: number; good: number; great: number };
/** The owner's Fair, Good and Great (native/pay_levels.py PayLevels.view, payLevels in the
 * zones view, levels in pulse.ruler). Andrew, Oct 27: the words never move with recent or past
 * pay; the owner sets them, and until then there are none. `mine` is null until set. */
export type PayLevels = { mine: LevelSet | null };

const levelSet = (v: unknown): LevelSet | null =>
  record(v) &&
  finite(v.fair) &&
  finite(v.good) &&
  finite(v.great) &&
  v.fair > 0 &&
  v.good > v.fair &&
  v.great > v.good
    ? { fair: v.fair, good: v.good, great: v.great }
    : null;

/** payLevels / pulse.ruler.levels as sent, or null when absent (an older collector). */
export function readPayLevels(v: unknown): PayLevels | null {
  return record(v) ? { mine: levelSet(v.mine) } : null;
}

/** What the Model demand card's zones compare with, every row the same. */
export type Yardstick = {
  /** 'mine': the owner's own levels; 'unset': a collector that keeps the owner's levels, none set
   * yet (no words); 'mac': this Mac's own hours, all models, last 7 days; 'gemma': Gemma's usual pay
   * (referenceTypical: this Mac's 72-h median, else its class's typical, else the Manager's bar). */
  basis: 'mine' | 'unset' | 'mac' | 'gemma';
  /** The Good level ($/h); null: nothing to compare with. */
  typical: number | null;
  /** Fair / Good / Great as multiples of `typical`. */
  steps: ZoneSteps;
  /** Fair / Good / Great in $/h ('mine', 'mac'), for the card's words; null on Gemma's usual
   * and 'unset'. */
  levels: { fair: number; good: number; great: number } | null;
  /** Gemma's middle half of hours on this Mac ('gemma', own history only). */
  p25: number | null;
  p75: number | null;
};

/** The card's yardstick. The owner's own levels (Andrew, Oct 27: fixed levels, never moved by
 * pay), class rows against the same $/h; from a collector that keeps them but with none set,
 * nothing ('unset': no words until the owner sets them). From an older collector: with
 * MAC_REFERENCE_MIN_HOURS warm hours whose usual one paid something, this Mac's own hours, Fair
 * from p50, Good from p75, Great from p90 (BK Main, Oct 7). Else Gemma's usual (`gemma`,
 * referenceTypical) at 0.5x / 1x / 2x, class rows against their class's typical gemma, as before
 * beta 56. */
export function cardYardstick(
  mac: MacReference | null | undefined,
  gemma: ReturnType<typeof referenceTypical>,
  payLevels?: PayLevels | null,
): Yardstick {
  if (payLevels?.mine) {
    const { fair, good, great } = payLevels.mine;
    return {
      basis: 'mine',
      typical: good,
      steps: { fair: fair / good, good: 1, great: great / good },
      levels: payLevels.mine,
      p25: null,
      p75: null,
    };
  }
  if (payLevels)
    return {
      basis: 'unset',
      typical: null,
      steps: DEFAULT_STEPS,
      levels: null,
      p25: null,
      p75: null,
    };
  // Fair from its usual hour, Good from a good hour, Great from a top hour.
  const [fair, good, great] = [mac?.p50, mac?.p75, mac?.p90];
  if (
    mac &&
    finite(mac.hours) &&
    mac.hours >= MAC_REFERENCE_MIN_HOURS &&
    finite(fair) &&
    finite(good) &&
    finite(great) &&
    fair > 0 &&
    good >= fair &&
    great >= good
  )
    return {
      basis: 'mac',
      typical: good,
      steps: { fair: fair / good, good: 1, great: great / good },
      levels: { fair, good, great },
      p25: null,
      p75: null,
    };
  const g =
    finite(gemma.usdPerHour) && gemma.usdPerHour > 0 ? gemma.usdPerHour : null;
  return {
    basis: 'gemma',
    typical: g,
    steps: DEFAULT_STEPS,
    levels: null,
    p25: gemma.basis === 'own' ? gemma.p25 : null,
    p75: gemma.basis === 'own' ? gemma.p75 : null,
  };
}

/** The card's ⓘ on this Mac's own hours ('' on Gemma's usual): "Fair, Good and Great compare a
 * model’s pay at its Load with this Mac’s own hours over the last 7 days, whatever model it
 * served: Fair = at least its usual hour (6.53¢/h, better than half of them), Good = a good hour
 * (11.20¢/h, better than 3 in 4), Great = a top hour (…, better than 9 in 10). …" */
export function yardstickNote(
  y: Yardstick,
  cents: (usdPerHour: number) => string,
): string {
  if (!y.levels) return '';
  const { fair, good, great } = y.levels;
  if (y.basis === 'mine')
    return `Fair, Good and Great are your own levels: Fair from ${cents(fair)}/h, Good from ${cents(good)}/h, Great from ${cents(great)}/h. They stay until you change them (under the zones). The Pulse places what this Mac earns now on the same scale.`;
  return `Fair, Good and Great compare a model’s pay at its Load with this Mac’s own hours over the last 7 days, whatever model it served: Fair = at least its usual hour (${cents(fair)}/h, better than half of them), Good = a good hour (${cents(good)}/h, better than 3 in 4), Great = a top hour (${cents(great)}/h, better than 9 in 10). Hours count when a model was loaded and ready, paid credits only (no base rewards); hours that paid nothing count too. The Pulse places what this Mac earns now on the same scale.`;
}

/** The zones view's context for the card's rows, from its yardstick. */
export const yardstickContext = (y: Yardstick) => ({
  typical: y.typical,
  steps: y.steps,
  classRows: y.basis === 'gemma' ? ('class' as const) : ('typical' as const),
});

/** The yardstick in words, under the bar key: "Good = pays at least a good hour
 * on this Mac (11.20¢/h: better than 3 in 4 hours, all models, last 7 days)", or, before this
 * Mac has 24 warm hours, "Good = pays at least what Gemma usually pays (6.37¢/h)". */
export function yardstickText(
  y: Yardstick,
  cents: (usdPerHour: number) => string,
): string {
  if (y.basis === 'mine' && y.levels)
    return `Good = pays at least your Good level (${cents(y.levels.good)}/h)`;
  if (y.basis === 'unset') return 'Set your Fair, Good and Great to rate the zones';
  if (y.basis === 'mac' && y.levels)
    return `Good = pays at least a good hour on this Mac (${cents(y.levels.good)}/h: better than 3 in 4 hours, all models, last 7 days)`;
  return `Good = pays at least what Gemma usually pays${y.typical != null ? ` (${cents(y.typical)}/h)` : ''}`;
}

/** Fair / Good / Great in $/h. */
export type ZoneLevels = { fair: number; good: number; great: number };

/** Fair / Good / Great in $/h on the yardstick: its own levels on this Mac's hours, else its steps
 * x Gemma's usual (0.5x / 1x / 2x); null with nothing to compare with. The Pulse's ruler and
 * Control → Manager's rule read the levels here; Model demand's rows go through the same typical x
 * steps (yardstickContext, zonesFor). */
export function yardstickLevels(y: Yardstick): ZoneLevels | null {
  if (y.levels) return y.levels;
  if (y.typical == null || !(y.typical > 0)) return null;
  return {
    fair: y.steps.fair * y.typical,
    good: y.steps.good * y.typical,
    great: y.steps.great * y.typical,
  };
}

/** The pay zones' one yardstick from the zones view (GET /api/optimizer?view=zones), for Model
 * demand (demand-glance.tsx) and Control → Manager's rule (switch-rules.tsx) alike: one code path,
 * one fallback, so Fair / Good / Great mean the same $/h on both. The Pulse's ruler
 * (lib/pulse-ruler.ts) puts the snapshot's copy of the same numbers through the same
 * referenceTypical and cardYardstick. `manager`: its home pay is the fallback only with a backend
 * too old to send Gemma's reference. */
export function viewYardstick(
  view:
    | {
        reference: GemmaReference | null | undefined;
        macReference: MacReference | null;
        cell: string | null;
        payLevels?: PayLevels | null;
      }
    | null
    | undefined,
  manager:
    | {
        evidence?: { homeUsdPerHour?: number | null } | null;
        home?: { usdPerHour?: number | null } | null;
      }
    | null
    | undefined,
  table: ZoneTable,
) {
  const reference = referenceTypical({
    reference: view?.reference,
    cell: view?.cell ?? null,
    managerBar:
      manager?.evidence?.homeUsdPerHour ?? manager?.home?.usdPerHour ?? null,
    table,
  });
  return {
    reference,
    yardstick: cardYardstick(view?.macReference, reference, view?.payLevels),
  };
}

/** A row's ≈$/h at a Load (requests per warm Mac): the figure the row shows there, or null where
 * it has none. */
export type PayAt = (pressure: number) => number | null;

/** How finely zonesOnPay walks the Load axis before it pins a crossing down. */
const PAY_STEP = 0.01;

/** Fair / Good / Great read off the row's own ≈$/h (Andrew, Oct 26: Gemma at about 1¢/h read
 * "Good" beside a Good level of 5.8¢/h). A row's zones are built from the curve or class bins it
 * stands on, at the pay they were made from; the ≈$/h beside the word is that same pay scaled by
 * what this Mac was paid over the last hours (scaleEstimate: the rings' ratio, a model's wave
 * factor) and, for a model this Mac does not serve, held to what Macs like it earn (rowEstimate).
 * So the word, the bar and "good from 0.38" said one thing and the figure another. Here each
 * threshold is the lowest Load from which `payAt` stays at or above that level, up to `top` (as a
 * class row's zoneThreshold reads its bins), so the word is the one the figure earns against the
 * same levels, wherever the figure comes from. Where the figure at `at` (the Load now) already
 * earns the level, the run it is in counts instead, up to `at`: a class row's figure can fall again
 * at busier Loads, and the word at the dot must still be the one the figure beside it earns. A
 * Load with no figure doesn't count against a threshold (as a table bin with no data doesn't). The
 * zones as built when there are no levels, no figure anywhere, or nothing to read (steady, none).
 * `unsure` is asked again of the new thresholds. */
export function zonesOnPay(
  zones: Zones,
  payAt: PayAt,
  levels: ZoneLevels | null,
  {
    at = null,
    curve,
    curves = null,
  }: { at?: number | null; curve?: PayCurve; curves?: PayCurves | null } = {},
): Zones {
  if (zones.kind !== 'zones' || !levels) return zones;
  const top = zones.top ?? BAR_MAX;
  const steps = Math.round(top / PAY_STEP);
  if (!(steps > 0)) return zones;
  const figure = (p: number) => {
    const usd = payAt(p);
    return finite(usd) ? usd : null;
  };
  const pay = Array.from({ length: steps + 1 }, (_, i) => figure(i * PAY_STEP));
  if (pay.every((usd) => usd === null)) return zones;
  const here = finite(at) ? Math.min(top, Math.max(0, at)) : null;
  const now = here === null ? null : figure(here);
  /** The lowest Load from which every Load with a figure pays at least `level`, up to the Load
   * now if the figure there earns it, else up to `top`; null: not even at the end of that walk. */
  const from = (level: number): number | null => {
    const anchored = here !== null && now !== null && now >= level;
    let hi: number | null = anchored ? here : null;
    let below = -1;
    for (
      let i = anchored ? Math.floor(here / PAY_STEP) : steps;
      i >= 0;
      i--
    ) {
      const usd = pay[i];
      if (usd === null) continue;
      if (usd < level) {
        below = i;
        break;
      }
      hi = i * PAY_STEP;
    }
    if (hi === null) return null;
    if (below < 0) return hi;
    // The crossing lies between those two Loads: a curve crosses once there, a table bin at its edge.
    let lo = below * PAY_STEP;
    let up: number = hi;
    for (let k = 0; k < 16; k++) {
      const mid = (lo + up) / 2;
      const usd = figure(mid);
      if (usd !== null && usd >= level) up = mid;
      else lo = mid;
    }
    return up;
  };
  const next: Zones = {
    ...zones,
    fair: from(levels.fair),
    good: from(levels.good),
    great: from(levels.great),
  };
  delete next.unsure;
  return unsureLowPay(next, curve, curves, null);
}

/** zonesOnPay for one row of the Model demand card: `payAt` is the row's own estimate (rowEstimate,
 * scaled as the card scales it: scaleEstimate) at each Load, read against the card's yardstick
 * levels. `at`: the row's Load now (the dot). `warm` and `requests`: the warm Macs and the active +
 * queued requests behind it, which a model this Mac does not serve needs to be priced as it would
 * join (requests / (warm + 1)). A Load is requests per warm Mac, counting at least one (native/
 * capacity_feed.py), so with no warm Mac a Load of 1 is one request. The dot's own requests give
 * the requests per unit of Load where both are known (the card's Load is the Manager's median of
 * five minutes, its requests a three-minute mean), which makes the figure at the dot the card's.
 * A stand-in class's row read against Gemma's usual is read against that usual scaled to this Mac,
 * as its figure is (tableZones). */
export function rowZonesOnPay({
  model,
  zones,
  curves,
  table = PAY_ZONE_TABLE,
  starting,
  cell,
  serving,
  at = null,
  warm,
  requests = null,
  yardstick,
  expected = null,
}: {
  model: string;
  zones: Zones;
  curves: PayCurves | null;
  table?: ZoneTable;
  /** This Mac's starting curve for the model (zonesFor's `starting(model)`). */
  starting?: StartingCurve | null;
  /** This Mac's class (`view.cell`), as rowEstimate's `boundCell`. */
  cell: string | null;
  serving: boolean;
  /** The row's Load now (requests per warm Mac), null with no reading. */
  at?: number | null;
  warm: number | null;
  /** The active + queued requests behind the row's Load now. */
  requests?: number | null;
  yardstick: Yardstick;
  /** The row's expected pay now, $/h (native/expected_pay.py via asPayEstimate): given, the
   * figure at the dot is this number and the curve only shapes it across Loads. */
  expected?: number | null;
}): Zones {
  // The levels the card prints, for a stand-in row too: its figure is already scaled to this Mac
  // (rowEstimate's stand-in ratio), so the word reads that figure against the printed levels.
  const levels = yardstickLevels(yardstick);
  if (!levels || zones.kind !== 'zones') return zones;
  const curve = curves?.models[model];
  // Requests behind a Load of 1: the dot's own where it has both, else one per warm Mac (at least
  // one), so a model with no warm Mac and a request queued is priced at that Load, not at 0.
  const perLoad =
    finite(requests) && requests > 0 && finite(at) && at > 0
      ? requests / at
      : finite(warm)
        ? Math.max(warm, 1)
        : null;
  const payAt: PayAt = (pressure) => {
    const reading = serving
      ? { serving, pressure, load: null, warm }
      : {
          serving,
          pressure,
          load: perLoad === null ? null : pressure * perLoad,
          warm,
        };
    const estimate = scaleEstimate(
      rowEstimate(model, zones, curve, curves, reading, table, starting, cell),
      curves,
      model,
    );
    return estimate ? estimate.usd : null;
  };
  if (!finite(expected) || expected < 0)
    return zonesOnPay(zones, payAt, levels, { at, curve, curves });
  // With expected pay (#126), figure(load) = expected x curve(load) / curve(Load now): the figure
  // at the dot is the number the row prints, so the word, the bar and "good from" read the same
  // pay (coordination audit, Oct 27). With no curve to shape it at the dot, it is flat.
  // The same dot zonesOnPay reads (clamped to the bar).
  const here = finite(at) ? Math.min(zones.top ?? BAR_MAX, Math.max(0, at)) : null;
  const anchor = here === null ? null : payAt(here);
  const shaped: PayAt =
    finite(anchor) && anchor > 0
      ? (pressure) => {
          const usd = payAt(pressure);
          return finite(usd) ? (expected * usd) / anchor : null;
        }
      : () => expected;
  return zonesOnPay(zones, shaped, levels, { at, curve, curves });
}

/** Median pressure in the buckets that start in the same local hour as `now` (7-day history). */
export function usualAtHour(
  points: { at: number; pressure: number | null }[],
  now: number,
): number | null {
  const hour = new Date(now * 1000).getHours();
  const values = points
    .filter(
      (p) =>
        finite(p.pressure) &&
        p.at < now - 3600 &&
        new Date(p.at * 1000).getHours() === hour,
    )
    .map((p) => p.pressure as number)
    .sort((a, b) => a - b);
  if (values.length < 3) return null;
  const mid = values.length >> 1;
  return values.length % 2 ? values[mid] : (values[mid - 1] + values[mid]) / 2;
}

/** Mean pressure, load and warm Macs over the last `seconds` of a chart (null without data). */
export function latest(
  points: {
    at: number;
    pressure: number | null;
    load: number | null;
    warm?: number | null;
  }[],
  seconds = 600,
) {
  const end = points.length ? points[points.length - 1].at : 0;
  const recent = points.filter(
    (p) => p.at >= end - seconds && finite(p.pressure),
  );
  if (!recent.length) return null;
  const mean = (k: 'pressure' | 'load' | 'warm') => {
    const v = recent.map((p) => p[k]).filter(finite);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  return {
    at: end,
    pressure: mean('pressure') as number,
    load: mean('load'),
    warm: mean('warm'),
  };
}

/** Bar position 0..1 on a log-ish scale: 0 at 0, ~0.34 at 0.25, ~0.65 at 1, 1 at BAR_MAX. */
export const BAR_MAX = 4;
export const BAR_TICKS = [0.1, 0.25, 0.5, 1, 2];
export const barPosition = (p: number) =>
  Math.min(
    1,
    Math.max(0, Math.log1p(Math.max(0, p) / 0.1) / Math.log1p(BAR_MAX / 0.1)),
  );

/** 0.4257 -> "0.43", 0.5 -> "0.5", 1.84 -> "1.8", 0.031 -> "0.03". */
export function pressureText(p: number) {
  if (p >= 1) return p.toFixed(1).replace(/\.0$/, '');
  return String(Number(p.toFixed(2)));
}

/** The shaded segments of a row's bar, left to right (no segment past `top`). */
export function zoneSegments(zones: Zones) {
  if (zones.kind !== 'zones') return [];
  const end = zones.top ?? BAR_MAX;
  const edges: { zone: Zone; from: number }[] = [{ zone: 'quiet', from: 0 }];
  for (const zone of ['fair', 'good', 'great'] as const) {
    const t = zones[zone];
    if (t != null && t < end) edges.push({ zone, from: t });
  }
  return edges.map((e, i) => ({
    zone: e.zone,
    from: e.from,
    to: i + 1 < edges.length ? edges[i + 1].from : end,
  }));
}

/** A part of a row's bar with nothing to shade (1.61 A2): the stripe past `top`, or the whole bar
 * of a row with no zones. `text` is the one line a tap or focus shows. */
export type ZoneGap = {
  from: number;
  /** BAR_MAX at the open end. */
  to: number;
  /** 'unseen': no ten-minute windows at these loads in the file's zone days (ZONE_SPAN); 'few':
   * under MIN_BIN_WINDOWS; 'unknown': a source that keeps no counts (the Oct 8 table, a starting or
   * generic guess, this Mac's own curve); 'norow': no row for this model at all. */
  why: 'unseen' | 'few' | 'unknown' | 'norow';
  text: string;
};

/** The reason a row with no zones at all gives. */
export const NO_ROW_TEXT = 'Too few Macs like yours run this model';

/** What is missing on a row's bar and why, left to right, from the data the row already has:
 * a network row (class, stand-in or same-chip) knows each bin's ten-minute windows. Bins past
 * `top` with the same reason are one gap. A row with a `top` at or past the bar's end, or steady,
 * has none. */
export function zoneGaps(zones: Zones): ZoneGap[] {
  if (zones.kind === 'none')
    return [{ from: 0, to: BAR_MAX, why: 'norow', text: NO_ROW_TEXT }];
  const past = zones.beyond?.at(-1)?.to;
  const top = past ?? zones.top;
  if (zones.kind !== 'zones' || top == null || !(top < BAR_MAX)) return [];
  const edges = PAY_ZONE_BIN_EDGES;
  const first = zones.windows ? edges.indexOf(top) : -1;
  const place = (from: number, to: number) =>
    to >= BAR_MAX
      ? `Load above ${pressureText(from)}`
      : `Load ${pressureText(from)} to ${pressureText(to)}`;
  const gap = (
    from: number,
    to: number,
    why: ZoneGap['why'],
    windows = 0,
  ): ZoneGap => ({
    from,
    to,
    why,
    text: `${place(from, to)}: ${
      why === 'unseen'
        ? 'not seen lately'
        : why === 'few'
          ? `only ${windows} of ${MIN_BIN_WINDOWS} readings`
          : past != null
            ? 'not seen on this Mac or Macs like it'
            : zones.source === 'own'
              ? 'not seen on this Mac'
              : 'not enough readings'
    }`,
  });
  if (first < 0) return [gap(top, BAR_MAX, 'unknown')];
  // One entry per bin past `top`, then neighbours with the same reason (and, for "only N of 12",
  // the same N) joined.
  const runs: {
    from: number;
    to: number;
    why: ZoneGap['why'];
    windows: number;
  }[] = [];
  for (let i = first; i < edges.length; i++) {
    if (finite(zones.usd?.[i])) continue;
    const windows = zones.windows?.[i] ?? 0;
    const why =
      windows <= 0 ? 'unseen' : windows < MIN_BIN_WINDOWS ? 'few' : 'unknown';
    const from = edges[i];
    const to = edges[i + 1] ?? BAR_MAX;
    const last = runs.at(-1);
    if (
      last &&
      last.to === from &&
      last.why === why &&
      (why !== 'few' || last.windows === windows)
    )
      last.to = to;
    else runs.push({ from, to, why, windows });
  }
  return runs.map((r) => gap(r.from, r.to, r.why, r.windows));
}

export const zoneLabel: Record<Zone | 'steady', string> = {
  quiet: 'Quiet',
  fair: 'Fair',
  good: 'Good',
  great: 'Great',
  steady: 'Steady',
};

/** A model with zones that never reaches Fair at any demand seen: low pay whatever the demand. */
export const lowPay = (zones: Zones) =>
  zones.kind === 'zones' &&
  zones.fair == null &&
  zones.good == null &&
  !zones.unsure;

/** The row's badge: the zone, but "Low pay" (not "Quiet") for a model with no zone to reach,
 * "Not enough data" when that isn't known (unsureLowPay). */
export const zoneChipText = (zone: Zone | 'steady', zones: Zones) =>
  zone === 'quiet' && zones.unsure
    ? 'Not enough data'
    : zone === 'quiet' && lowPay(zones)
      ? 'Low pay'
      : zoneLabel[zone];

/** "good from 0.43" / "never good on Macs like this" / "steady at any demand" for a row. */
export function thresholdText(zones: Zones) {
  if (zones.kind === 'steady') return 'pays about the same at any load';
  if (zones.kind === 'none') return 'not enough data to say what pays';
  if (zones.good != null) return `good from ${pressureText(zones.good)}`;
  if (zones.fair != null)
    return `fair from ${pressureText(zones.fair)}, never good so far`;
  if (zones.unsure === 'own') return 'paid fair or better on this Mac';
  if (zones.unsure === 'thin') return 'not enough data yet';
  return `low pay at any load seen${zones.top != null ? ` (up to ${pressureText(zones.top)})` : ''}`;
}

/** When class zones' numbers are from: "up to 31 days" (network view) or the static table's
 * dates ("Sep 30–Oct 8"). */
export const periodText = (zones: Zones) =>
  zones.from === 'network' ? ZONE_SPAN : PAY_ZONE_TABLE_RANGE;

export const sourceText = (zones: Zones, cellName: (cell: string) => string) =>
  zones.source === 'own'
    ? 'this Mac’s own pay'
    : zones.source === 'class'
      ? `Macs like this one (${cellName(zones.cell!)}), ${periodText(zones)}`
      : zones.source === 'similar'
        ? `${cellName(zones.cell!)} Macs (no public data yet for ${zones.for ? cellName(zones.for) : 'this Mac’s class'} Macs on this model), ${periodText(zones)}`
        : zones.source === 'chip'
          ? `${chipName(zones.cell)} Macs of any memory size, ${periodText(zones)}`
          : zones.source === 'starting'
            ? zones.scale
              ? 'a rough estimate from all Macs on the network (Darkbloom’s served tokens, any class)'
              : `BloomGauge’s starting estimates for Macs like yours${zones.thin ? ' (few Macs so far)' : ''}`
            : zones.source === 'generic'
              ? 'a cautious starting estimate'
              : 'no data yet';

/** The fine print for a stand-in's zones: "Estimated from M4 Max 64 GB Macs (no public data yet
 * for M3 Max 64 GB); their $/h are scaled to this Mac's memory speed and shown as a range." ''
 * for any other source. */
export function standInNote(zones: Zones[]) {
  const z = zones.find((x) => x.source === 'similar' && x.cell && x.for);
  return z
    ? `Zones marked so are estimated from ${classCellName(z.cell)} Macs (no public data yet for ${classCellName(z.for)} Macs on those models); their $/h are scaled to this Mac’s memory speed and shown as a range.`
    : '';
}

/** The fine print for same-chip zones: '' when no row uses them. */
export function chipNote(zones: Zones[]) {
  const z = zones.find((x) => x.source === 'chip');
  return z
    ? `Zones marked “${CHIP_LABEL}” use ${chipName(z.cell)} Macs of every memory size (${ZONE_SPAN}), where Macs with your memory size have no figures for the model. Pay differs with memory size, typically by a third, so they are a rough guide and never named best.`
    : '';
}

/** The fine print for starting zones: '' when no row uses them. */
export function startingNote(zones: Zones[]) {
  const starting = zones.filter((z) => z.source === 'starting');
  if (!starting.length) return '';
  const own = starting.some((z) => !z.scale)
    ? 'Zones marked as a starting estimate come from BloomGauge’s built-in figures for Macs with the model loaded, until this Mac has enough history of its own on that model; they are rougher, more so from few Macs.'
    : '';
  const scale = starting.some((z) => z.scale)
    ? 'Rough estimates come from the tokens Darkbloom says it served per loaded Mac, any class, idle Macs included; they are a wide guide until Macs like yours have figures.'
    : '';
  return [own, scale].filter(Boolean).join(' ');
}

/** The fine print's source for the class rows: "from up to 31 days of Macs like yours" (network
 * view), "from Sep 30–Oct 8" (the static table), or both. '' without class rows. */
export function classPeriodNote(zones: Zones[]) {
  const from = new Set(
    zones
      .filter((z) => z.source === 'class' || z.source === 'similar')
      .map((z) => z.from ?? 'table'),
  );
  const parts = [
    from.has('network') ? `from ${ZONE_SPAN} of Macs like yours` : '',
    from.has('table') ? `from ${PAY_ZONE_TABLE_RANGE}` : '',
  ].filter(Boolean);
  return parts.join(' and ');
}

/** How a class row's Macs were counted: the static table counts only Macs with the model loaded;
 * a network row says (its `method`); null: not said. */
export const zonesMethod = (z: Zones): ZoneMethod | null =>
  z.source !== 'class' && z.source !== 'similar'
    ? null
    : z.from === 'network'
      ? (z.method ?? null)
      : 'loaded';

/** The fine print's count for the class rows (Andrew, Oct 3): "Only Macs that had the model loaded
 * count." when every row says so; when a network row (or the network yardstick, `typicalMethod`)
 * is still the older count, that those rows also count Macs without the model loaded. '' when
 * no row says (an older backend or file) or there are no class rows. */
export function classMethodNote(
  zones: Zones[],
  typicalMethod: ZoneMethod | null = null,
) {
  const methods = zones
    .filter((z) => z.source === 'class' || z.source === 'similar')
    .map(zonesMethod);
  if (!methods.length) return '';
  if (methods.includes('legacy') || typicalMethod === 'legacy')
    return 'Some figures are older ones that also count Macs that offered the model without it loaded.';
  return methods.every((m) => m === 'loaded')
    ? 'Only Macs that had the model loaded count.'
    : '';
}

export type ZoneRow = {
  model: string;
  /** serving: what this Mac runs; home: the Manager's home model (not serving); ranked: one of
   * the models that would pay most at its Load now (topRows), nothing more to say. */
  role: 'serving' | 'home' | 'ranked';
  zones: Zones;
  pressure: number | null;
  zone: Zone | 'steady' | null;
  minutes: number | null;
};

/** The Manager facts the verdict ties itself to (lib/optimizer-manager.ts ManagerView). */
export type VerdictManager = {
  active: boolean;
  homeModel: string | null;
  excursionTarget: string | null;
  proposalTarget: string | null;
  arming: {
    model: string;
    checks: number | null;
    needed: number | null;
  } | null;
} | null;

const zonePhrase = (z: Zone | 'steady' | null, zones: Zones) =>
  z === 'great'
    ? 'is in its great zone'
    : z === 'good'
      ? 'is in its good zone'
      : z === 'fair'
        ? 'is fair'
        : z === 'steady'
          ? 'is steady'
          : z === 'quiet' && zones.unsure
            ? 'has too little data to say'
            : z === 'quiet' && lowPay(zones)
              ? 'has low pay at any load seen'
              : 'is quiet';

/** "Load 0.6 (good from 0.43), for 40 min" (glossary: Load, the requests per warm Mac). */
function reading(row: ZoneRow, first: boolean) {
  if (row.pressure == null) return '';
  const limit =
    row.zones.kind === 'zones' && row.zones.good != null
      ? ` (good from ${pressureText(row.zones.good)})`
      : row.zones.kind === 'zones' && row.zones.fair != null
        ? ` (never good here)`
        : '';
  const time =
    row.minutes != null && (row.zone === 'good' || row.zone === 'great')
      ? `, for ${row.minutes >= 90 ? `${Math.round(row.minutes / 60)} h` : `${row.minutes} min`}`
      : '';
  return `Load ${pressureText(row.pressure)}${limit}${time}`;
}

/** The Manager's trip, in two short parts, for the one line the Model demand card keeps in
 * words: "Trying Qwen 3.5 9B" + " · back to Gemma 4 26B when it fades". Null when it is not
 * trying, watching or moving to a model (the bars say the rest); a target the card has no row
 * for is not named, as the verdict does. */
export function managerStatus(
  rows: ZoneRow[],
  manager: Omit<NonNullable<VerdictManager>, 'active'>,
  label: (model: string) => string,
): { lead: string; rest: string } | null {
  const named = (model: string | null | undefined) =>
    model && rows.some((r) => r.model === model) ? label(model) : null;
  const away = named(manager.excursionTarget);
  if (away)
    return {
      lead: `Trying ${away}`,
      rest: ` · back to ${manager.homeModel ? label(manager.homeModel) : 'the Manager’s model'} when it fades`,
    };
  const arming = manager.arming ? named(manager.arming.model) : null;
  if (arming && manager.arming) {
    const { checks, needed } = manager.arming;
    return {
      lead: `Watching ${arming}`,
      rest:
        checks != null && needed != null
          ? ` · ${Math.min(checks, needed)} of ${needed} checks`
          : '',
    };
  }
  const moving = named(manager.proposalTarget);
  return moving ? { lead: `Switching to ${moving}`, rest: '' } : null;
}

/** One plain sentence for the top of the card. Information only: never "you should switch".
 * `rows` come best first (topRows: the most ¢/h at its Load now), so it leads with the top-ranked
 * model in its good or great zone: the serving model's own reading when that is it, else that
 * model and that this Mac stays put. `all`: every row the card has (not just the shown ones),
 * for what it says about every model ("Quiet for every model", "No other model is in its good
 * zone", "Not enough data yet"): a model outside the three, say one in its good zone with no pay
 * estimate, must not make those claims false (nightly check, Oct 8). */
export function verdict(
  rows: ZoneRow[],
  manager: VerdictManager,
  label: (model: string) => string,
  all: ZoneRow[] = rows,
): string {
  const serving = rows.find((r) => r.role === 'serving') ?? null;
  const every = [
    ...rows,
    ...all.filter((r) => !rows.some((x) => x.model === r.model)),
  ];
  const find = (model: string | null | undefined) =>
    model ? (rows.find((r) => r.model === model) ?? null) : null;
  const about = (row: ZoneRow, first = true) => {
    const text = reading(row, first);
    return `${label(row.model)} ${zonePhrase(row.zone, row.zones)}${text ? `: ${text}` : ''}.`;
  };
  const home = manager?.homeModel ?? null;
  if (manager?.active) {
    const away = find(manager.excursionTarget);
    if (away)
      return `${about(away)} The Manager is trying it while its load holds and goes back to ${home ? label(home) : 'the Manager’s model'} when it fades.`;
    const arming = manager.arming ? find(manager.arming.model) : null;
    if (arming && manager.arming) {
      const { checks, needed } = manager.arming;
      const progress =
        checks != null && needed != null
          ? ` (${Math.min(checks, needed)} of ${needed} checks)`
          : '';
      return `${about(arming)} The Manager is watching it${progress}.`;
    }
    const moving = find(manager.proposalTarget);
    if (moving) return `${about(moving)} The Manager is switching to it.`;
  }
  // The top-ranked row in its good or great zone (Andrew, Oct 7: the card's rows are the models
  // with the highest earning potential now); the serving model when it ranks first.
  // A same-chip row (a rough guide) is never named best.
  const lead =
    rows.find(
      (r) =>
        (r.zone === 'good' || r.zone === 'great') &&
        r.pressure != null &&
        r.zones.source !== 'chip',
    ) ?? null;
  const busy = lead !== serving ? lead : null;
  if (busy && serving) {
    const stay =
      manager && !manager.active
        ? `Automatic switching is off; this Mac stays on ${label(serving.model)}.`
        : `${manager ? 'The Manager' : 'BloomGauge'} is staying on ${label(serving.model)} for now.`;
    return `${about(busy)} ${stay}`;
  }
  if (!serving) return busy ? about(busy) : 'Waiting for Load readings.';
  // Another model in its good or great zone, shown or not.
  const otherGood = every.some(
    (r) =>
      r.model !== serving.model && (r.zone === 'good' || r.zone === 'great'),
  );
  if (
    serving.zone === 'good' ||
    serving.zone === 'great' ||
    serving.zone === 'steady'
  )
    return serving.zone === 'steady'
      ? `${label(serving.model)} pays about the same at any load on Macs like this one${otherGood ? '' : '; no other model is in its good zone'}.`
      : about(serving);
  if (every.every((r) => r.zones.kind === 'none'))
    return 'Not enough data yet to say what pays on this Mac.';
  const allQuiet = every.every((r) => r.zone === 'quiet' || r.zone == null);
  if (allQuiet) {
    const best =
      manager?.active && home === serving.model
        ? `; ${label(serving.model)} is still the best place to be`
        : '';
    return `Quiet for every model right now${best}.`;
  }
  return otherGood
    ? about(serving)
    : `${about(serving)} No other model is in its good zone.`;
}

/** How many models the card shows with a bar (Andrew, Oct 7: "the 3 that are the closest to
 * 'great' and have the highest earning potential at any given moment"). */
export const TOP_ROWS = 3;
/** How long the card keeps its order before ranking again, unless a model's zone changes. */
export const RANK_HOLD_MS = 5 * 60_000;

/** Which models the card ranks: every model with a Load reading now that this Mac can run (`fits`:
 * the Manager's candidates, its evidence rows and this Mac's pay curves; empty: not known yet, any
 * model counts), and the serving model whatever the list says. */
export function rankCandidates({
  serving,
  fits,
  load,
}: {
  serving: string | null;
  fits: Set<string>;
  /** Requests now by model (models with a reading). */
  load: Map<string, number>;
}): string[] {
  return [...load.keys()].filter(
    (m) => m === serving || !fits.size || fits.has(m),
  );
}

/** What a row is ranked on: its expected $/h at its Load now (rowEstimate, the row's "about
 * $X/h at this load"), its zone and its requests now. */
export type RankedRow = {
  model: string;
  zone: Zone | 'steady' | null;
  /** `basis`: a same-chip estimate ('chip') or a network-scale one (`scale`) never ranks first
   * (topRows). */
  estimate: {
    usd: number;
    basis?: PayEstimate['basis'];
    scale?: boolean;
  } | null;
  requests?: number | null;
};

const rankOf = (z: Zone | 'steady' | null) =>
  z == null ? -1 : z === 'steady' ? zoneRank.good : zoneRank[z];

/** Best first: the most $/h at its Load now; a model with no usable estimate always after every
 * model with one. Ties (and the no-estimate rows): the higher zone, more requests now, the id. */
export function compareRows(a: RankedRow, b: RankedRow): number {
  const ua = a.estimate?.usd;
  const ub = b.estimate?.usd;
  const ha = finite(ua);
  const hb = finite(ub);
  if (ha !== hb) return ha ? -1 : 1;
  if (ha && hb && ua !== ub) return ub - ua;
  return (
    rankOf(b.zone) - rankOf(a.zone) ||
    (b.requests ?? -1) - (a.requests ?? -1) ||
    (a.model < b.model ? -1 : a.model > b.model ? 1 : 0)
  );
}

/** The order the card last ranked, when, and the state it ranked on (rankKey). */
export type RankHold = { at: number; order: string[]; key: string };

/** What re-ranks at once: a model coming or going, any model's zone changing, an estimate
 * appearing or going (the zones view arriving), the serving model changing. Not the $/h
 * themselves, which move every poll. */
export function rankKey(rows: RankedRow[], serving: string | null): string {
  return [
    serving ?? '',
    ...rows
      .map((r) => `${r.model}:${r.zone ?? '-'}:${r.estimate ? 1 : 0}`)
      .sort(),
  ].join('|');
}

/** The best-paying row has a firm estimate when any row does: a same-chip estimate (a rough guide,
 * 1.61) or a network-scale one (any class, Oct 23) is placed after the best firm one, so it never
 * leads the card. */
const roughRow = (r: RankedRow) =>
  r.estimate?.basis === 'chip' || r.estimate?.scale === true;
function firmFirst<T extends RankedRow>(sorted: T[]): T[] {
  if (!sorted[0] || !roughRow(sorted[0])) return sorted;
  const firm = sorted.findIndex(
    (r) => finite(r.estimate?.usd) && !roughRow(r),
  );
  if (firm < 0) return sorted;
  return [sorted[firm], ...sorted.slice(0, firm), ...sorted.slice(firm + 1)];
}

/** The card's rows: the TOP_ROWS models with the most $/h at their Load now (compareRows; a
 * same-chip estimate never first, firmFirst), in an order held for RANK_HOLD_MS so rows don't
 * swap on every minute's poll, ranked again at once when rankKey changes (a zone change is what
 * the card is for). `serving`: the serving model's row when it isn't one of them (the card's
 * one-line "Serving: …"), else null. `hold`: keep it for the next call. */
export function topRows<T extends RankedRow>(
  rows: T[],
  {
    serving,
    hold,
    now,
    limit = TOP_ROWS,
    holdMs = RANK_HOLD_MS,
  }: {
    serving: string | null;
    hold: RankHold | null;
    now: number;
    limit?: number;
    holdMs?: number;
  },
): { rows: T[]; serving: T | null; hold: RankHold } {
  const key = rankKey(rows, serving);
  const byId = new Map(rows.map((r) => [r.model, r]));
  const keep =
    hold != null &&
    hold.key === key &&
    now >= hold.at &&
    now - hold.at < holdMs &&
    hold.order.length === Math.min(limit, rows.length) &&
    hold.order.every((m) => byId.has(m));
  const next: RankHold = keep
    ? hold
    : {
        at: now,
        order: firmFirst([...rows].sort(compareRows))
          .slice(0, limit)
          .map((r) => r.model),
        key,
      };
  const shown = next.order.map((m) => byId.get(m)!);
  const own = serving ? (byId.get(serving) ?? null) : null;
  return {
    rows: shown,
    serving: own && !next.order.includes(own.model) ? own : null,
    hold: next,
  };
}

function readTinyJobs(v: unknown): TinyJobs | null {
  return record(v) &&
    finite(v.jobs) &&
    v.jobs >= 0 &&
    finite(v.tiny) &&
    v.tiny >= 0 &&
    finite(v.share) &&
    v.share >= 0 &&
    v.share <= 1
    ? {
        jobs: v.jobs,
        tiny: v.tiny,
        share: v.share,
        on: v.on === true,
        baseUsd: finite(v.baseUsd) && v.baseUsd > 0 ? v.baseUsd : 0,
      }
    : null;
}

/** The zones view (GET /api/optimizer?view=zones), read defensively. An older backend answers
 * that URL with the full optimizer response: its manager is still used, curves are absent. */
export function readZonesView(value: unknown): {
  manager: unknown;
  cell: string | null;
  currentModel: string | null;
  payCurves: PayCurves | null;
  /** Tiny-job share of this Mac's last hour of paid jobs; null: none or an older backend. */
  tiny: TinyJobs | null;
  /** Catalog display names by model id ('Qwen 3.8 27B'). */
  names: Record<string, string>;
  /** This Mac's gemma reference; undefined from a backend that doesn't send it. */
  reference: GemmaReference | null | undefined;
  /** This Mac's own warm hours across all models (the card's yardstick); null: none or an
   * older backend. */
  macReference: MacReference | null;
  /** The owner's Fair, Good and Great and the suggestion for this Mac's type; null: an older
   * backend. */
  payLevels: PayLevels | null;
  /** The Manager's last-resort model (demand_fallback.MODEL, 'gpt-oss-20b'); null if unknown. */
  fallbackModel: string | null;
  /** Class rows from the hosted network view; null: none (no file yet, stale, or an older backend). */
  classZones: LiveZones | null;
  /** Starting curves by model, raw (lib/network-estimate startingCurveFor); undefined: none. */
  startingCurves: unknown;
  /** What the middle Mac of this class earned lately on each model by load, raw (read by
   * lib/typical-mac.ts readTypicalNow; native/typical_mac.py), shown beside the file's figure;
   * undefined or null: none (no fresh file, or an older backend, which sent `pooledCurves`
   * instead and is no longer read). */
  typicalNow: unknown;
  /** Macs like yours over their last 60 minutes, raw (lib/typical-mac.ts readLiveGroup;
   * native/live_group.py); undefined or null: none, or an older backend. */
  liveGroup: unknown;
} {
  if (!record(value)) throw Error('Waiting for the Manager’s reading.');
  const auto = record(value.demandAuto) ? value.demandAuto : null;
  const manager = 'manager' in value ? value.manager : (auto?.manager ?? null);
  const evidence =
    record(manager) && record(manager.evidence) ? manager.evidence : null;
  const cell =
    typeof value.cell === 'string'
      ? value.cell
      : typeof evidence?.cell === 'string'
        ? evidence.cell
        : null;
  const c = value.payCurves;
  let payCurves: PayCurves | null = null;
  if (
    record(c) &&
    finite(c.saturation) &&
    finite(c.floor) &&
    record(c.models)
  ) {
    const models: Record<string, PayCurve> = {};
    for (const [m, r] of Object.entries(c.models)) {
      if (
        record(r) &&
        finite(r.level) &&
        r.level >= 0 &&
        finite(r.exponent) &&
        finite(r.periods)
      )
        models[m] = {
          level: r.level,
          exponent: r.exponent,
          factor: finite(r.factor) ? r.factor : 1,
          hours: finite(r.hours) ? r.hours : 0,
          periods: r.periods,
          minPressure: finite(r.minPressure) ? r.minPressure : null,
          maxPressure: finite(r.maxPressure) ? r.maxPressure : null,
        };
    }
    payCurves = {
      saturation: c.saturation,
      floor: c.floor,
      models,
      recent:
        record(c.recent) && finite(c.recent.ratio) && c.recent.ratio > 0
          ? {
              ratio: c.recent.ratio,
              ...(finite(c.recent.ring) && c.recent.ring > 0
                ? { ring: c.recent.ring }
                : {}),
              hours: finite(c.recent.hours) ? c.recent.hours : 0,
            }
          : null,
      waves: readWaves(c.waves),
    };
  }
  const names: Record<string, string> = {};
  if (record(value.names)) {
    for (const [id, name] of Object.entries(value.names))
      if (typeof name === 'string' && name.trim()) names[id] = name;
  } else if (Array.isArray(value.models))
    for (const m of value.models)
      if (
        record(m) &&
        typeof m.id === 'string' &&
        typeof m.name === 'string' &&
        m.name.trim()
      )
        names[m.id] = m.name;
  const r = value.reference;
  const money = (v: unknown) => (finite(v) && v >= 0 ? v : null);
  const reference: GemmaReference | null | undefined = !('reference' in value)
    ? undefined
    : record(r) && finite(r.hours)
      ? {
          hours: r.hours,
          usdPerHour: money(r.usdPerHour),
          p25: money(r.p25),
          p75: money(r.p75),
        }
      : null;
  const mr = value.macReference;
  const macReference: MacReference | null =
    record(mr) && finite(mr.hours) && mr.hours >= 0
      ? {
          hours: mr.hours,
          p50: money(mr.p50),
          p75: money(mr.p75),
          p90: money(mr.p90),
        }
      : null;
  // demand_fallback.MODEL (demandAuto.fallback before beta 58 is not read).
  const fallbackName = value.fallbackModel;
  return {
    manager,
    cell,
    fallbackModel:
      typeof fallbackName === 'string' && fallbackName ? fallbackName : null,
    currentModel:
      typeof value.currentModel === 'string' ? value.currentModel : null,
    payCurves,
    tiny: readTinyJobs(value.tiny),
    names,
    reference,
    macReference,
    payLevels: readPayLevels(value.payLevels),
    classZones: readLiveZones(value.classZones),
    startingCurves: value.startingCurves,
    typicalNow: value.typicalNow,
    liveGroup: value.liveGroup,
  };
}
