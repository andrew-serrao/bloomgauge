// One Load reading per model (glossary, Andrew Oct 6: one name per number). The Model demand
// card's rows and the Pulse's Load line both take a model's Load and its usual from here, out
// of the same shared demand history (components/dashboard/demand-history.ts), so Overview never
// shows two Loads, or two "×usual" baselines, for the same model. Before beta 55 the Pulse read
// a live capacity snapshot against a 30-day usual ("Demand 1.3× usual · 135 requests on 376
// warm Macs") while the card read 0.14 requests per warm Mac.
//
// "Now" is a short window (Andrew, Oct 6 22:1x: Qwen 3.6's spike had fallen to <0.1 on the
// graph while the card still read "Load 0.39 … good zone for 4 min"): the mean of the last
// NOW_SECONDS when the history has at least two points in them, else its newest point (the
// 24 h history's 4-minute buckets: the newest one, still filling). The 10-minute mean only says
// whether Load is falling or rising. pay-zones latest() keeps its own 10-minute default for
// switch rules; the Python engine has its own windows.
//
// The usual (user enablement, Oct 16: "show × usual at minute 1, not day 2"): the model's Load at
// this hour over the last 7 days. This Mac's own recordings have it only after a day or two, and
// the network's hourly series (lib/usual-range.ts, the hosted file's last 168 hours) has it from
// the first minute. So until this Mac has recorded a week of its own, the usual is read from the
// network's series, the same demand the Mac records, and only if that has too few hours does
// the Mac's own short history stand in. From a week on, nothing changes: its own readings.
import { latest, usualAtHour } from './pay-zones';
import type { HourlyLoads } from './usual-range';

/** Load "now": the last 3 minutes of history (at least two points, else the newest one). */
export const NOW_SECONDS = 180;
/** The steadier mean "now" is compared with: the last 10 minutes. */
export const MEAN_SECONDS = 600;
/** Load now under half its 10-minute mean is "falling", over twice it "rising". */
export const TREND_FACTOR = 2;
/** Below this Load (requests per warm Mac) on both readings, a swing is noise: no word. */
export const TREND_MIN_LOAD = 0.1;
/** A Mac's own recordings stand in for the network's hourly series once they span a week (an
 * hour short, since the history starts whenever BloomGauge first ran). */
export const OWN_USUAL_SECONDS = 7 * 86400 - 3600;

/** Whose readings a usual Load stands on: this Mac's own, or the network's hourly counters. */
export type UsualFrom = 'own' | 'network';

export type LoadPoint = {
  at: number;
  /** Active + queued requests on the model. */
  load: number | null;
  /** Those requests per warm Mac: the glossary's Load. */
  pressure?: number | null;
  warm?: number | null;
};
export type LoadHistory = {
  models: {
    id: string;
    chart: LoadPoint[];
    /** Load now as the Manager reads it (native/capacity_feed.now_pressure: the median of the
     * newest 5 minutes, ending now). Absent from an older collector; null: no fresh reading. */
    nowPressure?: number | null;
  }[];
  to?: number;
  /** When this Mac's recording of the network began (the collector's first reading). */
  coverageStart?: number | null;
};

export type LoadReading = {
  model: string;
  /** The newest point of the day's history (seconds). */
  at: number;
  /** Load: requests per warm Mac now (NOW_SECONDS, else the newest point). */
  load: number;
  /** The active + queued requests and warm Macs behind it (the same short reading). */
  requests: number | null;
  warm: number | null;
  /** Load's mean over the last 10 minutes (MEAN_SECONDS), for `trend` only. */
  mean: number;
  /** "falling" when Load now is well under its 10-minute mean, "rising" well over it. */
  trend: 'falling' | 'rising' | null;
  /** The usual Load at this hour: the median over the last 7 days (null: too few days). */
  usual: number | null;
  /** Whose readings the usual stands on: this Mac's own, or the network's hourly counters
   * (null: no usual). */
  usualFrom: UsualFrom | null;
};

/** The day history's "now": its end, else its newest point. */
export function loadHistoryNow(day: LoadHistory): number {
  return day.to ?? Math.max(0, ...day.models.map((m) => m.chart.at(-1)?.at ?? 0));
}

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

/** Load trend from the short reading against the 10-minute mean (null: steady or noise). */
export function loadTrend(
  now: number,
  mean: number,
): 'falling' | 'rising' | null {
  if (!finite(now) || !finite(mean) || Math.max(now, mean) < TREND_MIN_LOAD)
    return null;
  if (now * TREND_FACTOR < mean) return 'falling';
  if (now > mean * TREND_FACTOR) return 'rising';
  return null;
}

/** A model's Load now and its usual at this hour, from the last day (`day`, 24 h) and week
 * (`week`, 7 d) of demand history; null without a reading in the last 10 minutes. `hourly`
 * (the network's hourly series) gives a Mac with under a week of its own history its usual at
 * once (usualLoadFrom); without it the usual is this Mac's own readings only. */
export function loadReading(
  day: LoadHistory | null | undefined,
  week: LoadHistory | null | undefined,
  model: string | null | undefined,
  hourly?: HourlyLoads | null,
): LoadReading | null {
  const row = model ? day?.models.find((m) => m.id === model) : null;
  if (!day || !row) return null;
  const points = row.chart.map((p) => ({
    at: p.at,
    pressure: p.pressure ?? null,
    load: p.load,
    warm: p.warm ?? null,
  }));
  const steady = latest(points, MEAN_SECONDS);
  if (!steady) return null;
  // Now: the last NOW_SECONDS with two points or more; else the newest point with a reading
  // (always one inside the 10 minutes, since `steady` found one).
  const end = steady.at;
  const recent = points.filter(
    (p) => p.at >= end - NOW_SECONDS && finite(p.pressure),
  );
  let i = points.length - 1;
  while (!finite(points[i].pressure)) i--;
  const newest = points[i];
  const now =
    recent.length >= 2
      ? latest(points, NOW_SECONDS)!
      : {
          at: end,
          pressure: newest.pressure as number,
          load: finite(newest.load) ? newest.load : null,
          warm: finite(newest.warm) ? newest.warm : null,
        };
  const usual = usualLoadFrom(day, week, row.id, hourly);
  // The Manager's own reading when the Mac sends one, so the card and the switch rules show and
  // act on the same Load now; the bucket mean above is the older collector's and the fallback.
  const load = finite(row.nowPressure) ? row.nowPressure : now.pressure;
  return {
    model: row.id,
    at: end,
    load,
    requests: now.load,
    warm: now.warm,
    mean: steady.pressure,
    trend: loadTrend(load, steady.pressure),
    usual: usual?.value ?? null,
    usualFrom: usual?.from ?? null,
  };
}

/** A model's usual Load at the day history's hour: the median of the same local hour over
 * the last 7 days; null with fewer than 3 such readings. See usualLoadFrom for whose. */
export function usualLoad(
  day: LoadHistory | null | undefined,
  week: LoadHistory | null | undefined,
  model: string,
  hourly?: HourlyLoads | null,
): number | null {
  return usualLoadFrom(day, week, model, hourly)?.value ?? null;
}

/** Whether this Mac's own history spans a week: its usual then stands on 7 days of its own
 * readings. `coverageStart` is when the collector first recorded the network. */
export function hasOwnWeek(
  day: LoadHistory | null | undefined,
  week: LoadHistory | null | undefined,
): boolean {
  const first = week?.coverageStart;
  return (
    !!day && finite(first) && loadHistoryNow(day) - first >= OWN_USUAL_SECONDS
  );
}

/** A model's usual Load at the hour of `now` from the network's hourly series (the hosted file's
 * last 168 hours): the median of the same local hour of day over the last 7 days, by the same
 * rule as this Mac's own (usualAtHour); null with fewer than 3 such hours. The hour in
 * progress is left out, and `now` is taken to the start of its hour, so a half-hour time zone
 * reads the hour it is in. */
export function networkUsual(
  loads: HourlyLoads | null | undefined,
  model: string,
  now: number,
): number | null {
  const series = loads?.models[model];
  if (!loads || !series || !finite(now)) return null;
  return usualAtHour(
    series.map((pressure, i) => ({ at: loads.start + i * 3600, pressure })),
    Math.floor(now / 3600) * 3600,
  );
}

/** A model's usual Load at the day history's hour and whose readings it stands on. A Mac with
 * a week of its own history goes by its own (the network's only fills a hole there). Before
 * that, the network's hourly series is the better week, so it comes first, and the Mac's own
 * short history is the stand-in when the network has too few hours. Without `hourly`: own only. */
export function usualLoadFrom(
  day: LoadHistory | null | undefined,
  week: LoadHistory | null | undefined,
  model: string,
  hourly?: HourlyLoads | null,
): { value: number; from: UsualFrom } | null {
  if (!day) return null;
  const now = loadHistoryNow(day);
  const own = usualAtHour(
    (week?.models.find((m) => m.id === model)?.chart ?? []).map((p) => ({
      at: p.at,
      pressure: p.pressure ?? null,
    })),
    now,
  );
  if (own != null && (!hourly || hasOwnWeek(day, week)))
    return { value: own, from: 'own' };
  const network = hourly ? networkUsual(hourly, model, now) : null;
  if (network != null) return { value: network, from: 'network' };
  return own != null ? { value: own, from: 'own' } : null;
}
