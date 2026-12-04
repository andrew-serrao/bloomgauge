// A model's usual range (1.61 A3): where its Load sat in 9 of 10 hours of the last week, and how
// the Load now compares ("busier than this in 62% of hours"). From the hourly series the network
// view already brings (GET /api/network/view, native/network_view.py: each model's `pressure`, the
// mean of each hour's active + queued requests per warm Mac, from the hosted file's last 168 hours;
// `start` is its first hour, UTC seconds). The same rule as Analysis > Compare by load's "Usual
// load" row (lib/analysis-compare.ts usualLoad), so the bar and the table show the same numbers:
// the 5th to the 95th percentile of the last 168 complete hours (the one in progress is left out).
// Missing is hidden, never 0 or NaN: too few hours, no series, no Load now.

/** The week the range covers, in hours. */
export const USUAL_WEEK_HOURS = 168;
/** Fewer hours with a reading than this and there is no usual range (a day's worth). */
export const USUAL_MIN_HOURS = 24;

/** The view's hourly series by model id, and the first hour's start (UTC seconds). */
export type HourlyLoads = {
  start: number;
  models: Record<string, (number | null)[]>;
};
export type UsualRange = {
  /** The 5th and the 95th percentile hour's Load. */
  lo: number;
  hi: number;
  /** Hours the range stands on (24 to 168). */
  hours: number;
  /** The share (0 to 1) of those hours busier than the Load now; null without a Load now. */
  busier: number | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

/** The hourly series of a /api/network/view response, read defensively; null when it has none
 * (no file yet, no class, an older backend). */
export function readHourlyLoads(value: unknown): HourlyLoads | null {
  if (!value || typeof value !== 'object') return null;
  const v = value as { start?: unknown; models?: unknown };
  if (!finite(v.start) || !Array.isArray(v.models)) return null;
  const models: HourlyLoads['models'] = {};
  for (const m of v.models as unknown[]) {
    if (!m || typeof m !== 'object') continue;
    const { id, pressure } = m as { id?: unknown; pressure?: unknown };
    if (typeof id !== 'string' || !Array.isArray(pressure)) continue;
    models[id] = pressure.map((x) => (finite(x) && x >= 0 ? x : null));
  }
  return Object.keys(models).length ? { start: v.start, models } : null;
}

/** The Loads of a model's last 168 complete hours with a reading, lowest first. */
export function weekLoads(
  loads: HourlyLoads | null | undefined,
  model: string,
  now: number,
): number[] {
  const series = loads?.models[model];
  if (!loads || !series || !finite(now)) return [];
  const end = Math.floor(now / 3600) * 3600;
  const out: number[] = [];
  series.forEach((value, i) => {
    const at = loads.start + i * 3600;
    if (value != null && at < end && at >= end - USUAL_WEEK_HOURS * 3600)
      out.push(value);
  });
  return out.sort((a, b) => a - b);
}

/** The usual range of a model's Load and how `load` (the Load now) compares; null when the
 * series is missing or short. `now`: UTC seconds. */
export function usualRange(
  loads: HourlyLoads | null | undefined,
  model: string,
  now: number,
  load: number | null | undefined,
): UsualRange | null {
  const hours = weekLoads(loads, model, now);
  const n = hours.length;
  if (n < USUAL_MIN_HOURS) return null;
  return {
    lo: hours[Math.floor(0.05 * n)],
    hi: hours[Math.max(0, Math.floor(0.95 * n) - 1)],
    hours: n,
    busier: finite(load) ? hours.filter((h) => h > load).length / n : null,
  };
}

/** "busier than this in 62% of hours"; "busiest this week" when no hour was busier and "every
 * hour" when all were, never "0%" or "100%" (under 1% says so; 99% at most otherwise). null
 * without a share. */
export function busierText(share: number | null | undefined): string | null {
  if (!finite(share) || share < 0 || share > 1) return null;
  if (share === 0) return 'busiest this week';
  if (share === 1) return 'busier than this in every hour';
  const pct = Math.round(share * 100);
  if (pct < 1) return 'busier than this in under 1% of hours';
  return `busier than this in ${Math.min(pct, 99)}% of hours`;
}
