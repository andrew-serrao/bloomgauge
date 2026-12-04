/**
 * The one expected pay per model on this Mac (native/expected_pay.py, served as rows[].expected by
 * GET /api/model-insights): this Mac's recent pay, else what Macs like yours are paid (their real
 * pay where enough of them share it, else priced by tokens), else a
 * rough network-wide figure. Every screen that says "about X¢ an hour now" reads it here instead
 * of drawing its own line (Analysis table and chart, the Overview's Load now rows).
 *
 * No React, so it runs under `node --test`.
 */
import { bandCentsText, centsText } from './model-pay';
import type { PayRank, Ranked } from './model-scores';
import type { PayEstimate } from './pay-zones';
import { readTypicalBand, type TypicalBand } from './typical-mac';

export type ExpectedTier = 'own' | 'class' | 'network';

export type Expected = {
  /** USD per hour; cents are x100. */
  usdPerHour: number;
  /** The band (USD per hour). From an estimator that sends `scored` (#142): where 8 in 10 of this
   * Mac's past hours landed against the estimate, `usdPerHour` x p10 to x p90 (a default width
   * while `scored` is 0). From an older one: x/÷3, which held about 3 hours in 4. */
  low: number;
  high: number;
  /** The dot: `usdPerHour` itself since Oct 29 (Andrew: one number per model, the Manager's), so
   * the band always holds it; older estimators sent the typical past hour (null: not sent). */
  mid: number | null;
  /** Past hours the band stands on (null: none measured; the default width). */
  scored: number | null;
  tier: ExpectedTier;
  /** 'Your recent pay' ('Your last hour' while it is the running model's), 'Macs like yours' or
   * 'Rough estimate'. */
  label: string;
  /** A 'class' figure from what Macs like yours were really paid (basis source 'shared'), not
   * their tokens at list price. */
  paid: boolean;
  /** The x/÷ of a `paid` figure's band when the shared file measured it from how far Macs like
   * yours strayed from the figure (null: the default width). */
  spread: number | null;
  /** A `paid` figure's Macs (basis macs): the fewest in any hour it averaged; null: unknown. */
  macs: number | null;
  /** With #171, own pay's share when it is blended with Macs like yours' real pay (basis
   * ownWeight); null: own pay alone, or not the own tier. */
  ownWeight: number | null;
  /** false for the rough network tier: shown, never a reason to switch. */
  switchable: boolean;
  windowMinutes: number | null;
  /** Unix seconds: the newest evidence behind it. */
  asOf: number | null;
  /** A big recent move, as a label only. */
  change: 'up' | 'down' | null;
  /** Own tier only: the figure is the last hour's pay, the model running now (basis lastHour;
   * Andrew, Oct 29). false: the 3 h + 24 h mean, or another tier. */
  lastHour?: boolean;
  /** The typical Mac of this Mac's type (else chip) on the model, the row's `typical`: what Pays
   * now draws where this Mac has too few hours (groupBandOf). Display only; absent from an older
   * backend. */
  group?: TypicalBand | null;
  /** The stretch the band holds 8 in 10 times, in hours: 3 when it is a pay rate over this
   * Mac's next 3 hours (Andrew, Oct 29), 1 for one hour, null when the estimator does not say. */
  bandHours?: number | null;
  /** USD per hour: where half of this Mac's past stretches landed, inside the band (own tier with
   * 10+ of them; native/expected_pay.middle_of). Drawn darker (Andrew, Oct 30: few hours land at
   * the bar's ends). null: not measured. */
  middle?: { low: number; high: number } | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/** One row's `expected`, or null: absent, null or malformed (a bad figure is never shown). */
export function readExpected(value: unknown): Expected | null {
  if (!record(value)) return null;
  const {
    usdPerHour,
    low,
    high,
    mid,
    scored,
    tier,
    label,
    switchable,
    basis,
    asOf,
  } = value;
  if (
    !finite(usdPerHour) ||
    usdPerHour < 0 ||
    !finite(low) ||
    !finite(high) ||
    low < 0 ||
    high < low ||
    (tier !== 'own' && tier !== 'class' && tier !== 'network')
  )
    return null;
  const window = record(basis) ? basis.windowMinutes : null;
  const span = record(basis) ? basis.bandHours : null;
  const paid = tier === 'class' && record(basis) && basis.source === 'shared';
  const spread = paid && record(basis) ? basis.spread : null;
  return {
    usdPerHour,
    low,
    high,
    mid: finite(mid) && mid >= low && mid <= high ? mid : null,
    scored: finite(scored) && scored >= 0 ? scored : null,
    tier,
    label: typeof label === 'string' && label ? label : tierLabel(tier),
    paid,
    spread: finite(spread) && spread > 1 ? spread : null,
    macs: paid && record(basis) && finite(basis.macs) && basis.macs >= 1 ? basis.macs : null,
    ownWeight:
      tier === 'own' && record(basis) && finite(basis.ownWeight) ? basis.ownWeight : null,
    switchable: switchable === true && tier !== 'network',
    windowMinutes: finite(window) && window > 0 ? window : null,
    asOf: finite(asOf) ? asOf : null,
    change:
      value.change === 'up' || value.change === 'down' ? value.change : null,
    bandHours: finite(span) && span >= 1 ? span : null,
    lastHour: tier === 'own' && record(basis) && finite(basis.lastHour),
    middle:
      tier === 'own' &&
      finite(value.middleLow) &&
      finite(value.middleHigh) &&
      low <= value.middleLow &&
      value.middleLow <= value.middleHigh &&
      value.middleHigh <= high
        ? { low: value.middleLow, high: value.middleHigh }
        : null,
  };
}

export const tierLabel = (tier: ExpectedTier) =>
  tier === 'own'
    ? 'Your recent pay'
    : tier === 'class'
      ? 'Macs like yours'
      : 'Rough estimate';

/** model id -> its expected pay, from a GET /api/model-insights answer. */
export function expectedByModel(report: unknown): Map<string, Expected> {
  const out = new Map<string, Expected>();
  const models = record(report) ? report.models : null;
  if (!Array.isArray(models)) return out;
  for (const row of models) {
    if (!record(row) || typeof row.id !== 'string') continue;
    const e = readExpected(row.expected);
    if (e) out.set(row.id, { ...e, group: readTypicalBand(row.typical) });
  }
  return out;
}

/** The expected pay as the Overview's row estimate: this Mac's own pay is 'own', Macs like yours
 * 'class', the rough network figure a 'starting' one marked `scale` (a rough guide, never first). */
export const asPayEstimate = (e: Expected): PayEstimate => ({
  usd: e.usdPerHour,
  basis: e.tier === 'network' ? 'starting' : e.tier,
  cell: null,
  ...(e.tier === 'network' ? { scale: true } : {}),
  expected: {
    low: e.low,
    high: e.high,
    mid: e.mid,
    scored: e.scored,
    label: e.label,
    tier: e.tier,
    bandHours: e.bandHours ?? null,
    paid: e.paid,
    ownWeight: e.ownWeight,
    macs: e.macs,
  },
});

/** The ranking's own models, scored by their expected pay (cents an hour) and put best first: what
 * "Which model pays best" and "What pays now" read, so they say what the Overview's rows, the bars
 * and the Analysis table say, not the old figure (a saved load priced by the pay curve). The
 * models stay the ranking's (the chart's lines and the serving flags do not move). A model with no
 * expected pay has no figure (null: nothing to stand on, as on the Overview's rows), listed after
 * every model with one in the order it came. The rough network guess is never first, as on the
 * Overview (topRows). */
export function rankOnExpected(
  rank: readonly Ranked[],
  expected: ReadonlyMap<string, Expected>,
): PayRank[] {
  const rows = rank.map((r) => {
    const e = expected.get(r.id);
    return {
      row: { ...r, score: e ? e.usdPerHour * 100 : null },
      rough: e?.tier === 'network',
    };
  });
  rows.sort((a, b) =>
    a.row.score === null || b.row.score === null
      ? Number(a.row.score === null) - Number(b.row.score === null)
      : b.row.score - a.row.score || a.row.id.localeCompare(b.row.id),
  );
  const firm = rows[0]?.rough
    ? rows.findIndex((r) => !r.rough && r.row.score !== null)
    : -1;
  if (firm > 0) rows.unshift(...rows.splice(firm, 1));
  return rows.map((r) => r.row);
}

const cents = (usd: number) => centsText(usd * 100);

/** "0.4 to 1.3¢" (the range an estimate carries; always shown beside it). */
export const rangeText = (e: Pick<Expected, 'low' | 'high'>) =>
  `${cents(e.low).replace('¢', '')} to ${cents(e.high)}`;

/** Past hours a band needs before it counts as measured on this Mac; under it the band is the
 * default width and drawn "rough" (dashed). The rough network tier is always rough. */
export const BAND_MEASURED_HOURS = 10;

export type Band = {
  /** Cents per hour. */
  low: number;
  /** The dot: the estimate the Manager uses. */
  mid: number;
  high: number;
  rough: boolean;
  /** Cents per hour: the darker middle, where half of past stretches landed; absent: none. */
  middle?: { low: number; high: number } | null;
};

/** The expected pay as a band for the chart and the Next hr cell, in cents per hour. */
export function bandOf(
  e: Pick<Expected, 'low' | 'high' | 'mid' | 'scored' | 'tier' | 'usdPerHour'> &
    Partial<Pick<Expected, 'paid' | 'spread' | 'middle'>>,
): Band {
  return {
    ...(e.middle ? { middle: { low: e.middle.low * 100, high: e.middle.high * 100 } } : {}),
    low: e.low * 100,
    mid: (e.mid ?? e.usdPerHour) * 100,
    high: e.high * 100,
    // A paid figure whose x/÷ the shared file measured from Macs like yours (#160) is measured,
    // though not on this Mac: drawn solid, not "too few hours".
    rough:
      e.tier === 'network' ||
      (e.scored !== null &&
        e.scored < BAND_MEASURED_HOURS &&
        !(e.tier === 'class' && e.paid && e.spread)),
  };
}

/** The band to draw for an expected pay: its own, else, where that is rough (too few hours on
 * this Mac, or the rough network figure) and the typical Mac of this Mac's type has a range, that
 * range (`group` set: drawn and labeled as other Macs', Andrew Oct 28). The dot stays the
 * Manager's figure (Andrew Oct 29: one figure a model, always tagged with its source), so the
 * typical Mac's range is drawn only around a dot it holds; and a figure from what Macs like yours
 * were really paid (step 2) keeps its own band, which is better than the list-price range. */
export function groupBandOf(
  e: Pick<
    Expected,
    'low' | 'high' | 'mid' | 'scored' | 'tier' | 'usdPerHour' | 'group'
  > &
    Partial<Pick<Expected, 'paid' | 'middle'>>,
): Band & { group: TypicalBand | null } {
  const own = bandOf(e);
  const g = e.group;
  if (
    !own.rough ||
    !g ||
    (e.tier === 'class' && e.paid) ||
    e.usdPerHour < g.low ||
    e.usdPerHour > g.high
  )
    return { ...own, group: null };
  return {
    low: g.low * 100,
    mid: e.usdPerHour * 100,
    high: g.high * 100,
    rough: false,
    group: g,
  };
}

/** "10–24¢", "0.6–2.2¢": the band as a Next hr cell (the header says per hour). */
export const bandText = (e: Pick<Expected, 'low' | 'high'>) =>
  bandCentsText(e.low * 100, e.high * 100);

/** What the number stands on, in one line, for a tapped cell. */
export function expectedWords(name: string, e: Expected): string {
  const how =
    e.tier === 'own'
      ? e.lastHour
        ? 'from what your Mac was paid on it over the last hour'
        : 'from what your Mac was paid on it over the last 3 and 24 hours'
      : e.tier === 'class'
        ? e.paid
          ? e.spread
            ? e.bandHours === 3
              ? 'from what Macs like yours were paid on it over the last few hours; the range is where 8 in 10 of their 3-hour stretches landed against that'
              : 'from what Macs like yours were paid on it over the last few hours; the range is how far one of their hours usually strayed from that'
            : 'from what Macs like yours were paid on it over the last few hours'
          : 'from what Macs like yours are being paid on it now, priced by tokens'
        : 'a rough guess from the whole network. It is never used to switch models';
  const move =
    e.change === 'up'
      ? ' It has been rising.'
      : e.change === 'down'
        ? ' It has been falling.'
        : '';
  const when =
    (e.bandHours ?? 1) > 1
      ? `now (${rangeText(e)} in most ${e.bandHours}-hour stretches)`
      : `over the next hour (${rangeText(e)})`;
  return `${name}: about ${cents(e.usdPerHour)} per hour serving ${when}, ${how}.${move}`;
}
