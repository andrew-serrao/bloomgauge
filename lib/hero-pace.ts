// The hero's dollars-per-hour line (Andrew, Oct 6 round 3: "include the dollars per hour
// graph underneath the earnings per hour pulse instead of having that open space there, on
// the same time scale as the tokens a minute"): under the ¢/h gauge, the last hour of the
// 60-second pace across every session of this Mac, drawn by the same graph as the tokens
// line (lib/hero-traffic: the same hour, the same switch marks). Nothing new is collected:
// the collector already keeps each snapshot's 60 s and 300 s pace per session
// (live_earnings.pulse_rates), read back from /api/pulse-history?scope=models.
import {
  SPARKLINE_SECONDS,
  clippedRuns,
  type ClippedRun,
  type TrafficPoint,
} from './hero-traffic';
import type { EarningsPulseData } from './earnings-pulse';

/** The window the line reads: the 60 s pace, as the tokens meter's 60 s rate. */
export const HERO_PACE_WINDOW = '60';

const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** Dollars per hour now from the 60 s window, or null when the pulse isn't live (never 0
 * for "no reading"). `connected`: the page has a fresh snapshot. */
export function paceNow(
  pulse: EarningsPulseData | undefined,
  connected: boolean,
): number | null {
  if (!connected || !pulse || pulse.status !== 'live') return null;
  const value = pulse.windows[HERO_PACE_WINDOW]?.ratePerHour;
  return finite(value) && value >= 0 ? value : null;
}

const modelList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((m): m is string => typeof m === 'string' && m.length > 0)
    : [];

/** /api/pulse-history?scope=models samples ({at, rate60} dollars per hour, each with its
 * sessionId) as graph points, every session in the span, each point carrying its
 * session's models (the switch marks). A null rate60 is a hole in the line. */
export function pacePoints(value: unknown): TrafficPoint[] {
  const data = value as { samples?: unknown; sessions?: unknown } | null;
  const samples = data?.samples;
  if (!Array.isArray(samples)) return [];
  const models = new Map<number, string[]>();
  if (Array.isArray(data?.sessions))
    for (const s of data.sessions) {
      const id = (s as { id?: unknown })?.id;
      if (typeof id === 'number')
        models.set(id, modelList((s as { models?: unknown }).models));
    }
  const points: TrafficPoint[] = [];
  for (const s of samples) {
    const at = (s as { at?: unknown })?.at;
    if (!finite(at)) continue;
    const rate = (s as { rate60?: unknown }).rate60;
    const session = (s as { sessionId?: unknown }).sessionId;
    const known = typeof session === 'number' ? models.get(session) : undefined;
    points.push({
      at,
      rate: finite(rate) && rate >= 0 ? rate : null,
      ...(known?.length ? { models: known } : {}),
    });
  }
  return points.sort((a, b) => a.at - b.at);
}

type Fetch = (
  url: string,
  init?: { signal?: AbortSignal },
) => Promise<{ ok: boolean; json(): Promise<unknown> }>;

/** The hour's pace across every session (scope=models: the collector answers for this
 * Mac's sessions, never a client-chosen one), or null when the answer failed. Never throws. */
export async function loadPaceSeed(
  fetchFn: Fetch,
  now: number,
  signal?: AbortSignal,
): Promise<TrafficPoint[] | null> {
  try {
    const response = await fetchFn(
      `/api/pulse-history?scope=models&from=${now - SPARKLINE_SECONDS}&to=${now}`,
      { signal },
    );
    return response.ok ? pacePoints(await response.json()) : null;
  } catch {
    return null;
  }
}

/** The next "nice" step (1 · 1.5 · 2 · 2.5 · 3 · 4 · 5 · 6 · 8 × a power of ten) at or above
 * `peak` dollars, never below 1¢: a typical 6¢/h reads 0–8¢, not 0–$1. */
export function niceMoneyCeiling(peak: number): number {
  if (!(peak > 0.01)) return 0.01;
  const magnitude = 10 ** Math.floor(Math.log10(peak));
  // Whole tenths of a cent: 1.5 × 0.1 is 0.15, not 0.15000000000000002.
  const exact = (n: number) => Math.round(n * 1e4) / 1e4;
  for (const step of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10])
    if (peak <= exact(step * magnitude)) return exact(step * magnitude);
  return exact(10 * magnitude);
}

/** The line's top while this Mac has no money ruler yet (lib/pulse-ruler 'learning'): the
 * hour's peak (or the reading now, if higher), rounded up. */
export function paceScale(
  points: readonly TrafficPoint[],
  rate: number | null,
  end: number,
  seconds = SPARKLINE_SECONDS,
): number {
  let peak = rate ?? 0;
  for (const p of points)
    if (p.rate != null && p.at >= end - seconds && p.at <= end && p.rate > peak)
      peak = p.rate;
  return niceMoneyCeiling(peak);
}

/** The hour graph's top for one line (Andrew, Oct 10: "for larger models it needs to adjust"):
 * the fixed top (the meter's own end: the money ruler, or the serving model's tokens top), or
 * the hour's peak rounded up when that is higher, so a big model's line fits. It only grows:
 * a small model's graph keeps the fixed top. The meters keep their fixed scale. */
export function graphTop(
  fixed: number,
  points: readonly TrafficPoint[],
  rate: number | null,
  end: number,
): number {
  const peak = paceScale(points, rate, end);
  return Number.isFinite(fixed) && fixed > 0 ? Math.max(fixed, peak) : peak;
}

/** The line's top (beta 57, Andrew Oct 7: one money ruler for the whole Mac; the graph "should
 * be able to show all earnings"): the ruler's own top (lib/pulse-ruler, the 99th percentile of
 * this Mac's warm minutes over 7 days, rounded up), the same as the ¢/h meter's end, for every
 * model and hour; the hour's peak only while there is no ruler. Before, it was 4× the
 * time-adjusted model reference: 15¢ at Wed 5 PM, the line off the top 64% of the hour. */
export function paceTop(
  rulerTop: number | null | undefined,
  points: readonly TrafficPoint[],
  rate: number | null,
  end: number,
): number {
  return rulerTop != null && Number.isFinite(rulerTop) && rulerTop > 0
    ? rulerTop
    : paceScale(points, rate, end);
}

/** Where the line went above its top: one small ▲ per run at the top edge (the line itself
 * leaves the plot there rather than running flat along the edge, lib/hero-traffic
 * sparklinePath `overflow`). */
export function paceOver(
  points: readonly TrafficPoint[],
  end: number,
  top: number,
): ClippedRun[] {
  return clippedRuns(points, end, top);
}

/** The faint dashed 'avg' line: where this Mac's average warm hour sits on the line's scale,
 * 0…1 from the bottom; null without one or above the top. */
export function paceAvg(avg: number | null | undefined, top: number): number | null {
  return avg != null && Number.isFinite(avg) && avg > 0 && top > 0 && avg < top
    ? avg / top
    : null;
}
