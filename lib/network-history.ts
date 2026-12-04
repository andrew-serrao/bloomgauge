/**
 * Network history for a model this Mac has served little or not at all (Andrew, Oct 3: "Same
 * thing for the historical data"): how busy the model has been across Darkbloom by hour of day
 * and by day, from the collector's own minute readings (opt_network, read through the existing
 * GET /api/network/models?from=&to=, native/model_demand.py: ~360 averaged buckets per model).
 * Shown labelled "Network history, not this Mac's"; display only, never a Manager input.
 */
import { median, TYPICAL_MIN_DAYS, type HourOf } from './macs-like-yours';

export const PROFILE_DAYS = 14;
/** An hour of day needs readings on this many dates, as Macs like yours' typical day. */
export const PROFILE_MIN_DAYS = TYPICAL_MIN_DAYS;
/** A day needs about a quarter of its buckets (~6 of 25 with 14 days' 56-minute buckets). */
export const DAY_MIN_BUCKETS = 6;

/** One bucket of /api/network/models' `chart`: averages over `bucketSeconds` from `at`. */
export type DemandPoint = {
  at: number;
  active: number | null;
  queued: number | null;
  pressure: number | null;
  warm: number | null;
};
type Levels = {
  pressure: number | null;
  active: number | null;
  queued: number | null;
  warm: number | null;
};
export type HourProfile = Levels & { hour: number; days: number };
export type DayProfile = Levels & { day: string; at: number; buckets: number };
export type DemandProfile = {
  hours: HourProfile[];
  days: DayProfile[];
  /** The hour of day with the highest typical demand (null: no hour has enough dates). */
  busiest: number | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const localHour: HourOf = (at) => new Date(at * 1000).getHours();
/** This Mac's local date ('2026-10-03') and the start of that day. */
const localDay = (at: number) => {
  const d = new Date(at * 1000);
  d.setHours(0, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, '0');
  return {
    key: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`,
    at: d.getTime() / 1000,
  };
};
const mean = (xs: number[]) =>
  xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null;
const levels = (
  points: DemandPoint[],
  pick: (xs: number[]) => number | null,
): Levels => {
  const of = (k: keyof Levels) =>
    pick(points.map((p) => p[k]).filter((v): v is number => finite(v)));
  return {
    pressure: of('pressure'),
    active: of('active'),
    queued: of('queued'),
    warm: of('warm'),
  };
};

/** By hour of day (local): the median over the last PROFILE_DAYS of the buckets centred in that
 * hour, with PROFILE_MIN_DAYS dates; by day: each date's mean, from DAY_MIN_BUCKETS buckets. Only
 * buckets with a pressure reading (warm Macs) count; missing time is never a zero. */
export function demandProfile(
  chart: DemandPoint[],
  bucketSeconds: number,
  now: number,
  hourOf: HourOf = localHour,
  dayOf: (at: number) => { key: string; at: number } = localDay,
  days = PROFILE_DAYS,
): DemandProfile {
  const from = now - days * 86400;
  const half =
    finite(bucketSeconds) && bucketSeconds > 0 ? bucketSeconds / 2 : 0;
  const byHour: DemandPoint[][] = Array.from({ length: 24 }, () => []);
  const hourDays: Set<string>[] = Array.from({ length: 24 }, () => new Set());
  const byDay = new Map<string, { at: number; points: DemandPoint[] }>();
  for (const p of chart) {
    const mid = p.at + half;
    if (!finite(p.at) || !finite(p.pressure) || p.pressure < 0) continue;
    if (mid < from || mid > now) continue;
    const h = hourOf(mid),
      d = dayOf(mid);
    byHour[h].push(p);
    hourDays[h].add(d.key);
    const day = byDay.get(d.key) ?? { at: d.at, points: [] };
    day.points.push(p);
    byDay.set(d.key, day);
  }
  const hours = byHour.map((points, hour) => {
    const n = hourDays[hour].size;
    const ok = n >= PROFILE_MIN_DAYS;
    return {
      hour,
      days: n,
      ...(ok
        ? levels(points, median)
        : { pressure: null, active: null, queued: null, warm: null }),
    };
  });
  const dayRows = [...byDay.entries()]
    .sort((a, b) => a[1].at - b[1].at)
    .map(([day, { at, points }]) => ({
      day,
      at,
      buckets: points.length,
      ...(points.length >= DAY_MIN_BUCKETS
        ? levels(points, mean)
        : { pressure: null, active: null, queued: null, warm: null }),
    }));
  let busiest: number | null = null;
  for (const h of hours)
    if (
      h.pressure != null &&
      (busiest == null || h.pressure > (hours[busiest].pressure ?? -1))
    )
      busiest = h.hour;
  return { hours, days: dayRows, busiest };
}

/** The model's chart from /api/network/models, read defensively ([] when missing). */
export function readDemandChart(
  value: unknown,
  model: string,
): { chart: DemandPoint[]; bucketSeconds: number } {
  const v = value as {
    models?: { id?: unknown; chart?: unknown }[];
    bucketSeconds?: unknown;
  } | null;
  const row = Array.isArray(v?.models)
    ? v.models.find((m) => m && m.id === model)
    : undefined;
  const n = (x: unknown) => (finite(x) ? x : null);
  const chart = Array.isArray(row?.chart)
    ? (row.chart as Record<string, unknown>[])
        .filter((p) => p && finite(p.at))
        .map((p) => ({
          at: p.at as number,
          active: n(p.active),
          queued: n(p.queued),
          pressure: n(p.pressure),
          warm: n(p.warm),
        }))
    : [];
  return {
    chart,
    bucketSeconds: finite(v?.bucketSeconds) ? v.bucketSeconds : 0,
  };
}

/** '9 PM', '12 AM': an hour of day in words (local, en-US). */
export const hourText = (hour: number) =>
  `${hour % 12 || 12} ${hour < 12 ? 'AM' : 'PM'}`;

/** History → Demand & earnings shows the network's history under a model with less than a day of
 * paired warm time on this Mac (or not enough for the collector's repeatable()). */
export const THIN_HOURS = 24;
export const thinHistory = (report: {
  model?: string | null;
  repeatable?: boolean;
  summary: { hours: number | null };
}) =>
  !!report.model &&
  (report.repeatable === false || (report.summary.hours ?? 0) < THIN_HOURS);

/** The section's label, as on the Demand tab's estimates. */
export const NETWORK_HISTORY_LABEL = 'Network history, not this Mac’s';
