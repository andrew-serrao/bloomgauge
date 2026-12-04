// The Pulse's money ruler (beta 57; Andrew, Oct 7 ~17:45): the ¢/h meter and the hour graph
// read ONE money scale for the whole Mac. His words: the meter "should always be the same scale,
// should not be based on historical average of the current time, should be based on the average
// of warm hours historically… If I see Gemma at 20 cent per hour at 1pm and it says supercharged
// and the pointer is towards the right end of the meter, I should see that exact same readout at
// 2am. To show how earnings… are vs the historical average at that time of day, just show that
// as a 'x.x normally at this time'." And the graph "should be able to show all earnings".
//
// Before: the needle rated the pace against this model's time-adjusted history
// (native/live_earnings.py historical_baseline, weekday_hour first): at Wed 5 PM it was 3.09¢
// from ~3 h of Wednesdays, so 14.35¢ read "4.27× On fire" and the graph's ¢ top (4× that) was
// 15¢, the line off the top for ~64% of the hour. By hour of day that reference swung from 1.8¢
// to 13¢.
//
// Now: the snapshot's pulse.ruler (native/collector.py pulse_ruler) carries this Mac's own warm
// hours over the last 7 days, every model: the SAME hours and the same code path as Model
// demand's pay zones (lib/pay-zones.ts cardYardstick), so one word means one thing everywhere:
//   Quiet   below a typical hour (p50)
//   Fair    a typical hour or better (p50 to p75)
//   Good    a top-quarter hour (p75)
//   Great   a top-tenth hour (p90)
//   On fire above this Mac's best hours (p99 of hours); the Pulse only, never a model's estimate
// The meter and the graph run from 0 to the 99th percentile of this Mac's warm minutes' pay,
// rounded up (niceMoneyCeiling): the same for every model, every hour and every window chip. A
// faint 'avg' marks the average warm hour. Time of day is words only, under the meter:
// "2.3× normal for 5 PM" (this clock hour ±1 h, all days, the last 14 days; hourNormals).
// Too few warm hours of its own: Model demand's own fallback (Gemma's usual on this Mac, else
// its hardware class's, at 0.5× / 1× / 2×; the meter's top 4× it, the beta 56 rule), else no
// words yet ('learning'; the graph then runs to the hour's peak, lib/hero-pace paceScale). The
// class's usual is the network's live one where Model demand uses it (classTypicals → zoneTable,
// beta 58; nightly check Oct 9: the Pulse read only the static table).
import {
  MAC_REFERENCE_MIN_HOURS,
  cardYardstick,
  readLiveZones,
  readPayLevels,
  referenceTypical,
  yardstickLevels,
  zoneLabel,
  zoneTable,
  type GemmaReference,
  type LiveZones,
  type MacReference,
  type PayLevels,
  type Zone,
} from './pay-zones';
import { niceMoneyCeiling } from './hero-pace';
import { ratioText } from './glossary';

/** pulse.ruler as the collector sends it (native/collector.py pulse_ruler). */
export type PulseRulerData = {
  hours: number;
  models: number;
  p50: number | null;
  p75: number | null;
  p90: number | null;
  p99Hour: number | null;
  avg: number | null;
  p99Minute: number | null;
  /** This Mac's usual $/h at this local clock hour ±1 h, every day alike, last 14 days before
   * today; null without 3 dates and 2 hours of warm time near this hour. */
  normal: { hour: number; ratePerHour: number; hours: number; days: number } | null;
  gemma: GemmaReference | null;
  cell: string | null;
  /** The owner's levels and the suggestion for this Mac's type (pay_levels.py); null from an
   * older collector. */
  levels: PayLevels | null;
  /** The network's typical Gemma $/h per class of this chip (collector.class_typicals), as
   * classZones carries it; null without class zones (an older collector, or none fresh). */
  classTypicals: LiveZones | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const money = (v: unknown) => (finite(v) && v >= 0 ? v : null);
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

/** pulse.ruler read defensively; null when absent (an older collector) or malformed. */
export function readPulseRuler(value: unknown): PulseRulerData | null {
  if (!record(value) || !finite(value.hours) || value.hours < 0) return null;
  const n = value.normal;
  const g = value.gemma;
  return {
    hours: value.hours,
    models: finite(value.models) ? value.models : 0,
    p50: money(value.p50),
    p75: money(value.p75),
    p90: money(value.p90),
    p99Hour: money(value.p99Hour),
    avg: money(value.avg),
    p99Minute: money(value.p99Minute),
    normal:
      record(n) &&
      finite(n.hour) &&
      n.hour >= 0 &&
      n.hour < 24 &&
      finite(n.ratePerHour) &&
      n.ratePerHour > 0
        ? {
            hour: Math.floor(n.hour),
            ratePerHour: n.ratePerHour,
            hours: finite(n.hours) ? n.hours : 0,
            days: finite(n.days) ? n.days : 0,
          }
        : null,
    gemma:
      record(g) && finite(g.hours)
        ? {
            hours: g.hours,
            usdPerHour: money(g.usdPerHour),
            p25: money(g.p25),
            p75: money(g.p75),
          }
        : null,
    cell: typeof value.cell === 'string' && value.cell ? value.cell : null,
    levels: readPayLevels(value.levels),
    classTypicals: liveTypicals(value.classTypicals),
  };
}

/** classTypicals as classZones without model rows (readLiveZones' checks), or null. */
function liveTypicals(value: unknown): LiveZones | null {
  if (!record(value)) return null;
  const classes: Record<string, unknown> = {};
  for (const [cell, c] of Object.entries(value))
    if (record(c)) classes[cell] = { ...c, models: {} };
  const live = readLiveZones({ generatedAt: null, classes });
  return live && Object.keys(live.classes).length ? live : null;
}

/** The meter's top before this Mac has its own minutes: × the yardstick (beta 56's dial). */
export const FALLBACK_TOP_STEPS = 4;

export type PulseRuler = {
  /** 'mine': the owner's own levels; 'unset': none set yet (no words until they are); 'mac':
   * this Mac's own last 7 days; 'gemma' / 'class': Model demand's fallback (Gemma's usual on this
   * Mac, or its hardware class's); 'learning': nothing to place the pay on yet. */
  source: 'mine' | 'unset' | 'mac' | 'gemma' | 'class' | 'learning';
  /** Fair / Good / Great from, $/h (Model demand's levels); null while learning. */
  levels: { fair: number; good: number; great: number } | null;
  /** On fire from, $/h: above this Mac's best hours (p99); own hours only. */
  fire: number | null;
  /** The average warm hour, $/h: the 'avg' mark; own hours only. */
  avg: number | null;
  /** The meter's and the hour graph's ¢ top, $/h; null while learning. */
  top: number | null;
  /** Warm hours behind it ('mac'). */
  hours: number;
};

/** The ruler from pulse.ruler, through Model demand's own yardstick (cardYardstick): the same
 * p50 / p75 / p90 and the same fallback, never a second copy of them. */
export function pulseRuler(value: unknown): PulseRuler {
  const data = readPulseRuler(value);
  const mac: MacReference | null = data
    ? { hours: data.hours, p50: data.p50, p75: data.p75, p90: data.p90 }
    : null;
  const gemma = referenceTypical({
    reference: data?.gemma ?? null,
    cell: data?.cell ?? null,
    managerBar: null,
    // Model demand's class rows: the network's typical from enough windows, else the table's.
    table: zoneTable(data?.classTypicals ?? null),
  });
  const y = cardYardstick(mac, gemma, data?.levels);
  if (
    (y.basis === 'mac' || y.basis === 'mine') &&
    y.levels &&
    data
  ) {
    const { great } = y.levels;
    // On fire, avg and the top's peak are this Mac's own hours, whoever set the words.
    const own = data.hours >= MAC_REFERENCE_MIN_HOURS;
    const fire =
      own && data.p99Hour != null && data.p99Hour > great ? data.p99Hour : null;
    // The top holds the words: never below On fire (or Great) itself.
    const peak = Math.max(own ? (data.p99Minute ?? 0) : 0, fire ?? great);
    return {
      source: y.basis,
      levels: y.levels,
      fire,
      avg: own && data.avg != null && data.avg > 0 ? data.avg : null,
      top: niceMoneyCeiling(peak),
      hours: data.hours,
    };
  }
  if (y.basis === 'unset')
    return { source: 'unset', levels: null, fire: null, avg: null, top: null, hours: data?.hours ?? 0 };
  const levels = yardstickLevels(y);
  if (levels && y.typical != null && gemma.basis != null) {
    return {
      source: gemma.basis === 'own' ? 'gemma' : 'class',
      levels,
      fire: null,
      avg: null,
      top: niceMoneyCeiling(FALLBACK_TOP_STEPS * y.typical),
      hours: data?.hours ?? 0,
    };
  }
  return {
    source: 'learning',
    levels: null,
    fire: null,
    avg: null,
    top: null,
    hours: data?.hours ?? 0,
  };
}

export type PulseZone = Zone | 'fire';

/** Where a ¢/h sits on the ruler: Quiet, Fair, Good, Great or On fire; null without levels or
 * a reading. Each word from its own level up, as Model demand's zoneAt. Never time of day. */
export function pulseZone(
  usdPerHour: number | null | undefined,
  ruler: PulseRuler,
): PulseZone | null {
  if (!finite(usdPerHour) || !ruler.levels) return null;
  const v = Math.max(0, usdPerHour);
  if (ruler.fire != null && v >= ruler.fire) return 'fire';
  if (v >= ruler.levels.great) return 'great';
  if (v >= ruler.levels.good) return 'good';
  if (v >= ruler.levels.fair) return 'fair';
  return 'quiet';
}

export const pulseZoneLabel: Record<PulseZone, string> = {
  quiet: zoneLabel.quiet,
  fair: zoneLabel.fair,
  good: zoneLabel.good,
  great: zoneLabel.great,
  fire: 'On fire',
};

/** The meter in Model demand's pay-zone look (Andrew, Oct 7 19:1x: the meter's zone colours
 * "should match"): the word is Model demand's chip (.pay-zone-chip, data-zone), On fire in
 * Great's chip with its own word. */
export const pulseZoneChip: Record<PulseZone, Zone> = {
  quiet: 'quiet',
  fair: 'fair',
  good: 'good',
  great: 'great',
  fire: 'great',
};

/** The arc's bands: Model demand's zone-bar segment colors (app/globals.css .pay-zone-segment),
 * the On fire range in Great's. Tokens only. */
export const pulseBandColor: Record<PulseZone, string> = {
  quiet: 'var(--c-1c2430)',
  fair: 'var(--c-275c43)',
  good: 'var(--c-309c6e)',
  great: 'var(--c-5fdda3)',
  fire: 'var(--c-5fdda3)',
};

/** The needle and the big ¢/h number: one color, the hour graph's ¢ line (the "per hour"
 * legend), never per zone. */
export const PULSE_COLOR = 'var(--c-82efb5)';

/** The arc as Model demand's zone bar, curved: each zone's range on the ruler, 0…1 of the
 * top, left to right (no band past the top). Empty without levels (the plain track). */
export function rulerBands(
  ruler: PulseRuler,
  top: number | null | undefined = ruler.top,
): { zone: PulseZone; from: number; to: number; color: string }[] {
  if (!ruler.levels || top == null || !(top > 0)) return [];
  const all: { zone: PulseZone; at: number }[] = [
    { zone: 'quiet', at: 0 },
    { zone: 'fair', at: ruler.levels.fair },
    { zone: 'good', at: ruler.levels.good },
    { zone: 'great', at: ruler.levels.great },
  ];
  if (ruler.fire != null) all.push({ zone: 'fire', at: ruler.fire });
  const edges = all.filter((e) => e.at < top);
  return edges.map((e, i) => ({
    zone: e.zone,
    from: Math.max(0, e.at / top),
    to: i + 1 < edges.length ? edges[i + 1].at / top : 1,
    color: pulseBandColor[e.zone],
  }));
}

/** The meter for a ¢/h on the ruler: the needle's travel (0…1 of the top), pinned at the end
 * above it (`over`; the number stays exact), the word and its chip, the arc's bands, and where
 * the 'avg' mark sits. One color for the needle and the number (PULSE_COLOR). `rated` false (a window that hasn't settled): the needle still shows the number on the
 * scale, with no word yet. */
export function rulerDial(
  usdPerHour: number | null | undefined,
  ruler: PulseRuler,
  rated = true,
) {
  const top = ruler.top;
  const valid = finite(usdPerHour) && top != null && top > 0;
  const value = valid ? Math.max(0, usdPerHour) : 0;
  const zone = rated && valid ? pulseZone(value, ruler) : null;
  return {
    top,
    fraction: valid ? Math.min(1, value / top) : 0,
    over: valid && value > top,
    zone,
    label: zone ? pulseZoneLabel[zone] : null,
    chip: zone ? pulseZoneChip[zone] : null,
    color: PULSE_COLOR,
    bands: rulerBands(ruler, top),
    avg:
      ruler.avg != null && top != null && top > 0 && ruler.avg < top
        ? ruler.avg / top
        : null,
  };
}

/** "5 PM", "12 AM": a local clock hour as the time-of-day line says it. */
export function clockHourText(hour: number): string {
  const h = ((Math.floor(hour) % 24) + 24) % 24;
  return `${h % 12 === 0 ? 12 : h % 12} ${h < 12 ? 'AM' : 'PM'}`;
}

/** The line under the meter: the meter's ¢/h against this Mac's normal at this clock hour, every day
 * alike, "2.3× normal for 5 PM (all days)" (on a phone "2.3× normal for 5 PM"); null when the
 * hour has too little history or there's no reading. */
export function normalLine(
  usdPerHour: number | null | undefined,
  value: unknown,
  mobile = false,
): string | null {
  const normal = readPulseRuler(value)?.normal;
  if (!normal || !finite(usdPerHour) || usdPerHour < 0 || !(normal.ratePerHour > 0)) return null;
  // A tiny normal makes a huge ratio ("2000.0×"): anything past 10× reads "over 10×".
  const ratio = usdPerHour / normal.ratePerHour;
  const text = `${ratio > 10 ? 'over 10×' : ratioText(ratio)} normal for ${clockHourText(normal.hour)}`;
  return mobile ? text : `${text} (all days)`;
}

/** The meter's ⓘ about its scale, in plain words with this Mac's own ¢: what the scale is, what
 * each word means here, and that time of day is the line underneath. */
export function rulerAbout(
  ruler: PulseRuler,
  cents: (usdPerHour: number) => string,
): string {
  const under =
    'The line under it compares that ¢/h with this Mac’s normal at this hour, every day alike (last 14 days).';
  if (ruler.source === 'unset')
    return `The meter has no words until you set your Fair, Good and Great under Model demand’s zones. ${under}`;
  if (!ruler.levels || ruler.top == null)
    return `The meter gets your Mac’s own scale after 24 warm hours; until then it has no words and runs to the hour’s peak. ${under}`;
  const { fair, good, great } = ruler.levels;
  if (ruler.source === 'mine')
    return (
      `The meter uses your own levels, the same for every model and hour, 0 to ${cents(ruler.top)}: ` +
      `Quiet below ${cents(fair)}, Fair from ${cents(fair)}, Good from ${cents(good)}, Great from ${cents(great)}` +
      `${ruler.fire != null ? `, On fire from ${cents(ruler.fire)} (above this Mac’s best hours)` : ''}. ` +
      `${ruler.avg != null ? `avg ${cents(ruler.avg)} is this Mac’s average warm hour. ` : ''}` +
      `Change them under Model demand’s zones. ${under}`
    );
  if (ruler.source === 'mac')
    return (
      `The meter is your Mac’s own scale, the same for every model and hour: its last 7 days, all models, 0 to ${cents(ruler.top)}. ` +
      `Quiet below ${cents(fair)} (a typical hour), Fair from ${cents(fair)}, Good from ${cents(good)} (a top-quarter hour), Great from ${cents(great)} (a top-tenth hour)` +
      `${ruler.fire != null ? `, On fire from ${cents(ruler.fire)} (above its best hours)` : ''}. ` +
      `${ruler.avg != null ? `avg ${cents(ruler.avg)} is its average warm hour. ` : ''}` +
      `Model demand uses the same words. ${under}`
    );
  const whose =
    ruler.source === 'gemma' ? 'Gemma’s usual pay on this Mac' : 'Gemma’s usual pay on Macs like yours';
  return (
    `${(ruler.hours ?? 0) >= 24 ? 'While your Mac’s own hours pay too little to rate' : 'Until your Mac has 24 warm hours'}, the meter’s scale is ${whose} (${cents(good)}), as on Model demand: ` +
    `Quiet below ${cents(fair)}, Fair from ${cents(fair)}, Good from ${cents(good)}, Great from ${cents(great)}; 0 to ${cents(ruler.top)}. ${under}`
  );
}
