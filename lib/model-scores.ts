/**
 * Model scores (Analysis > Best model, 1.62). The saved score is the one this Mac already keeps
 * every minute (native/opportunity_lab.py, price-pressure-v1): a model's load (active + queued
 * requests per warm Mac since 1.63; active only before) times its blended list price per million
 * tokens. The idea is Ben
 * Buschmann's Darkbloom model scores (darkbloom.benbuschmann.com). The page shows it as pay:
 * lib/model-pay.ts turns each reading back into a load and prices it in cents an hour.
 *
 * This file reads GET /api/opportunities and arranges it for the page: no React, so it runs under
 * `node --test`.
 */
import { yTicks } from './analysis-compare';

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

/** The chart's window, picked under the chart (Andrew, Oct 22): a day, three days, a week or 30
 * days. The day is always read (it ranks the models); a longer one is read when picked. */
export type ScoreWindow = '1d' | '3d' | '7d' | '30d';
export const SCORE_WINDOWS: readonly {
  id: ScoreWindow;
  label: string;
  hours: number;
}[] = [
  { id: '1d', label: '1 d', hours: 24 },
  { id: '3d', label: '3 d', hours: 72 },
  { id: '7d', label: '7 d', hours: 168 },
  { id: '30d', label: '30 d', hours: 720 },
];
export const DEFAULT_SCORE_WINDOW: ScoreWindow = '1d';
/** A remembered or typed window read back: anything that is not one of the four is the day. */
export const scoreWindow = (value: unknown): ScoreWindow =>
  SCORE_WINDOWS.find((w) => w.id === value)?.id ?? DEFAULT_SCORE_WINDOW;
export const windowHours = (win: ScoreWindow) =>
  SCORE_WINDOWS.find((w) => w.id === win)!.hours;
/** Expected pay by model over time (Overview, Andrew Oct 28) reads the per-minute log, which keeps
 * about a week, so its picker stops at 7 d and a remembered 30 d draws the week. */
export const EXPECTED_WINDOWS = SCORE_WINDOWS.filter((w) => w.id !== '30d');
export const expectedWindow = (win: ScoreWindow): ScoreWindow =>
  win === '30d' ? '7d' : win;
/** "24 hours", "3 days", "7 days", "30 days": a window in words (the chart's spoken label). */
export const windowWords = (hours: number) =>
  hours <= 24 ? `${hours} hours` : `${Math.round(hours / 24)} days`;
/** The least a longer window averages (Andrew, Oct 22: the 30 d lines were hard to read, most on a
 * phone, where a month is a few hundred points in a few hundred pixels). A day keeps its screen's
 * own average; 3 days average at least an hour, a week 3 hours, and 30 days a day, which also
 * flattens the daily rhythm so the line shows the trend across days. */
export const WINDOW_SMOOTH: Readonly<Record<ScoreWindow, number>> = {
  '1d': 0,
  '3d': 3600,
  '7d': 3 * 3600,
  '30d': 24 * 3600,
};
/** What a window's lines average: the screen's own average, or this window's least if longer. */
export const windowSmooth = (win: ScoreWindow, smooth: number) =>
  Math.max(smooth, WINDOW_SMOOTH[win]);

/** Each point is the mean of the readings in the hours up to it (3 by default): a line shows the
 * trend, not every minute's noise. */
export const SMOOTH_SECONDS = 3 * 3600;
export type ScoreAverage = '20m' | '1h' | '3h' | '12h';
export const SCORE_AVERAGES: readonly {
  id: ScoreAverage;
  label: string;
  seconds: number;
}[] = [
  { id: '20m', label: '20 min', seconds: 20 * 60 },
  { id: '1h', label: '1 h', seconds: 3600 },
  { id: '3h', label: '3 h', seconds: SMOOTH_SECONDS },
  { id: '12h', label: '12 h', seconds: 12 * 3600 },
];
/** The average the home and Analysis open on (1.62, Andrew Oct 20: "make that graph more
 * responsive"): 20 minutes, the span the Manager's Standard rule holds a lead for, so a lead that
 * would switch the Mac shows up on the line within minutes. A 3 hour average moved by a ninth of
 * a 20 minute change. */
export const NOW_AVERAGE: ScoreAverage = '20m';
/** "20-minute average", "3-hour average": the average in the words under a chart. */
export const averageWords = (id: ScoreAverage) =>
  ({
    '20m': '20-minute average',
    '1h': '1-hour average',
    '3h': '3-hour average',
    '12h': '12-hour average',
  })[id];
/** What one point of a line averages, in words: the average chosen, or the Mac's step where that
 * is wider (a week arrives in 34 minute steps, 30 days in 145 minute ones): "20-minute", "2.4-hour". */
export function pointWords(smooth: number, step: number | null) {
  const seconds = Math.max(smooth, step ?? 0);
  return seconds < 3600
    ? `${Math.round(seconds / 60)}-minute`
    : `${Number((seconds / 3600).toFixed(1))}-hour`;
}
/** The longest average, and what a read starts before its window unless it asks for less. */
export const LEAD_SECONDS = 12 * 3600;
/** The chart starts with this many models (best score first), and the one this Mac serves. */
export const TOP_SHOWN = 5;

/** What to ask /api/opportunities for a window: the window itself and the hours before it that
 * the average reaches back (`lead`, twelve unless the caller knows its average), so the first
 * point of the line already has its full average. A shorter lead makes the Mac's buckets finer:
 * it answers about 300 of them, so a day and 20 minutes comes in 5 minute steps, a day and 12
 * hours in 8. */
export function scoreRange(hours: number, now: number, lead = LEAD_SECONDS) {
  return {
    from: Math.floor(now - hours * 3600 - lead),
    to: Math.floor(now),
  };
}

// -- Reading the answer -------------------------------------------------------------------------

export type ScoreReport = {
  /** The Mac's clock when it answered. */
  at: number;
  /** The models this Mac is serving. */
  serving: string[];
  /** The models this Mac has locally, with the blended list price per million tokens behind each
   * one's latest score (null: none), in the app's order (best score first). */
  models: { id: string; blend: number | null }[];
  /** Saved readings, oldest first, one per bucket; a bucket with none has no scores (a gap).
   * `loads` is the mean load behind each score (the Mac sends it from 1.63 on): pay and load are
   * drawn from it, so a list price that moved never skews an older day. */
  history: {
    at: number;
    scores: Record<string, number>;
    loads?: Record<string, number>;
  }[];
  /** When this Mac saved its first reading, so a chart can say where its data starts; null: not
   * said. */
  since: number | null;
  /** Seconds one history step covers (the Mac's bucket: 5 minutes on a day, 145 on 30 days);
   * null: not said. */
  step: number | null;
};

/** GET /api/opportunities read defensively: null unless it is ours; a malformed row, model or
 * score is left out, never read as 0. */
export function readScores(value: unknown): ScoreReport | null {
  if (!record(value) || !finite(value.at) || !Array.isArray(value.history))
    return null;
  const history: ScoreReport['history'] = [];
  const numbers = (from: Record<string, unknown>) =>
    Object.fromEntries(
      Object.entries(from).filter(
        (entry): entry is [string, number] => finite(entry[1]) && entry[1] >= 0,
      ),
    );
  for (const row of value.history) {
    if (!record(row) || !finite(row.at) || !record(row.scores)) continue;
    history.push({
      at: row.at,
      scores: numbers(row.scores),
      ...(record(row.loads) ? { loads: numbers(row.loads) } : {}),
    });
  }
  history.sort((a, b) => a.at - b.at);
  const latest = record(value.latest) ? value.latest : null;
  const models: ScoreReport['models'] = [];
  if (latest && Array.isArray(latest.models))
    for (const m of latest.models)
      if (record(m) && typeof m.id === 'string' && m.id && m.available === true)
        models.push({
          id: m.id,
          blend: finite(m.blend) && m.blend > 0 ? m.blend : null,
        });
  const serving =
    latest && Array.isArray(latest.selected)
      ? latest.selected.filter((id): id is string => typeof id === 'string')
      : [];
  return {
    at: value.at,
    serving,
    models,
    history,
    since: finite(value.coverageStart) ? value.coverageStart : null,
    step:
      finite(value.bucketSeconds) && value.bucketSeconds > 0
        ? value.bucketSeconds
        : null,
  };
}

/** A Mac whose first reading came after the window began says so (a new install shows what it
 * has): "Readings start Oct 12." Only on the longer windows, where the empty left side would
 * otherwise read as a fault. */
export function readingsStart(report: ScoreReport | null, hours: number) {
  if (!report || report.since === null || hours <= 24) return '';
  // Six hours of slack: the first read of a window starts a little before its edge.
  if (report.since <= report.at - hours * 3600 + 6 * 3600) return '';
  return `Readings start ${new Date(report.since * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' })}.`;
}

// -- Lines and the ranking ----------------------------------------------------------------------

export type ScorePoint = { at: number; score: number | null };

const scoreAt = (row: ScoreReport['history'][number], id: string) =>
  Object.hasOwn(row.scores, id) ? row.scores[id] : null;

/** One model's line: at each saved reading, the mean of its readings in the `smooth` seconds up
 * to it (three hours by default). A bucket with no reading of its own stays a gap (null), as every
 * chart here leaves one. */
export function smoothSeries(
  history: ScoreReport['history'],
  id: string,
  smooth = SMOOTH_SECONDS,
): ScorePoint[] {
  return history.map((row, i) => {
    if (scoreAt(row, id) === null) return { at: row.at, score: null };
    let sum = 0;
    let count = 0;
    for (let j = i; j >= 0 && history[j].at > row.at - smooth; j--) {
      const v = scoreAt(history[j], id);
      if (v !== null) {
        sum += v;
        count++;
      }
    }
    return { at: row.at, score: sum / count };
  });
}

/** The line's latest number, unless it is older than the hours it averages. */
export function latestScore(
  series: ScorePoint[],
  now: number,
  smooth = SMOOTH_SECONDS,
): number | null {
  for (let i = series.length - 1; i >= 0; i--)
    if (series[i].score !== null)
      return now - series[i].at <= smooth ? series[i].score : null;
  return null;
}

export type Ranked = {
  id: string;
  score: number;
  /** The load the score implies (score / blend), for the worked example; null: no price. */
  load: number | null;
  blend: number | null;
  serving: boolean;
};

/** The models this Mac has, best latest score first (ties by id); a model with no recent score
 * is not listed. */
export function rankModels(
  report: ScoreReport,
  smooth = SMOOTH_SECONDS,
): Ranked[] {
  const out: Ranked[] = [];
  for (const m of report.models) {
    const score = latestScore(
      smoothSeries(report.history, m.id, smooth),
      report.at,
      smooth,
    );
    if (score === null) continue;
    out.push({
      id: m.id,
      score,
      load: m.blend ? score / m.blend : null,
      blend: m.blend,
      serving: report.serving.includes(m.id),
    });
  }
  return out.sort((a, b) => b.score - a.score || a.id.localeCompare(b.id));
}

/** A model in the ranking the screens read: `score` is null where the ranking has no figure for it
 * (rankOnExpected: a model with no expected pay), after every model with one. */
export type PayRank = Omit<Ranked, 'score'> & { score: number | null };

/** A ranked model that has a figure (for `rank.find(hasScore)`: the best one with a number). */
export const hasScore = (r: PayRank): r is PayRank & { score: number } =>
  r.score !== null;

/** The lines the chart starts with: the best few and the model(s) this Mac serves. */
export function defaultShown(
  rank: readonly Pick<Ranked, 'id' | 'serving'>[],
): string[] {
  return rank.filter((r, i) => i < TOP_SHOWN || r.serving).map((r) => r.id);
}

// -- The chart ----------------------------------------------------------------------------------

/** Where the labels under the line chart go: every hour on 4 h, every third hour on 12 h, every
 * sixth hour on a day, the start of each local day on 3 and 7 days, and on 30 days the start of
 * every fifth local day counted back from the newest (dates, since a weekday repeats), at local
 * clock times, never within a twenty-fifth of either end. A day starts at its first hour that
 * exists: midnight, or 1 AM where the clocks skip it. */
export function timeTicks(from: number, to: number, hours: number) {
  const out: { at: number; x: number; kind: 'hour' | 'day' | 'date' }[] = [];
  const day = hours <= 24;
  const every = hours <= 4 ? 1 : hours <= 12 ? 3 : 6;
  const d = new Date(from * 1000);
  d.setMinutes(0, 0, 0);
  for (let i = 0; i <= hours + 1; i++) {
    const before = d.getDate();
    d.setHours(d.getHours() + 1);
    const at = d.getTime() / 1000;
    const x = (at - from) / (to - from);
    if (x <= 0.04 || x >= 0.96) continue;
    if (day ? d.getHours() % every === 0 : d.getDate() !== before)
      out.push({ at, x, kind: day ? 'hour' : 'day' });
  }
  // A month of weekday names would repeat and crowd: dates, every fifth day.
  if (hours > 24 * 10)
    return out
      .filter((_, i) => (out.length - 1 - i) % 5 === 0)
      .map((t) => ({ ...t, kind: 'date' as const }));
  return out;
}

export type ScorePlan = {
  from: number;
  to: number;
  ticks: number[];
  yMax: number;
  /** Decimals for the tick labels. */
  digits: number;
  xTicks: ReturnType<typeof timeTicks>;
  /** Per model, runs of points as [0..1 across, 0..1 up]; a gap ends a run. */
  lines: {
    id: string;
    runs: [number, number][][];
    last: [number, number] | null;
    /** Pay right now (the `live` figure of scorePlan) as 0..1 up, or null: none for this model. */
    live: number | null;
  }[];
};

/** Each line's reading at time `at`, for the readout under the pointer: the nearer of the two
 * points either side, or nothing where `at` falls in a gap (either side has no score) or off
 * the line's ends. */
export function scoresAt(
  lines: readonly { id: string; points: readonly ScorePoint[] }[],
  at: number,
): { id: string; at: number; score: number }[] {
  return lines.flatMap((line) => {
    const pts = line.points;
    const next = pts.findIndex((p) => p.at >= at);
    if (next < 0) return [];
    const after = pts[next];
    if (after.at === at)
      return after.score === null
        ? []
        : [{ id: line.id, at, score: after.score }];
    const before = next > 0 ? pts[next - 1] : null;
    if (!before || before.score === null || after.score === null) return [];
    const p = at - before.at <= after.at - at ? before : after;
    return [{ id: line.id, at: p.at, score: p.score as number }];
  });
}

/** The chart for these lines over the last `hours` up to `now`. */
export function scorePlan(
  lines: readonly { id: string; points: readonly ScorePoint[] }[],
  hours: number,
  now: number,
  /** Each model's figure right now, in the line's own unit (the chart's rings at its right edge,
   * Andrew Oct 21: the 20-minute average of 15-minute readings runs about 17 minutes behind). */
  live?: ReadonlyMap<string, number>,
): ScorePlan {
  const to = now;
  const from = now - hours * 3600;
  const inside = (p: ScorePoint): p is { at: number; score: number } =>
    p.score !== null && p.at >= from && p.at <= to;
  let high = 0.01;
  for (const line of lines)
    for (const p of line.points) if (inside(p)) high = Math.max(high, p.score);
  const liveOf = (id: string) => {
    const v = live?.get(id);
    return typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null;
  };
  for (const line of lines) high = Math.max(high, liveOf(line.id) ?? 0);
  const ticks = yTicks(high);
  const yMax = ticks[ticks.length - 1];
  const digits = ticks.some(
    (t) => Math.abs(t * 100 - Math.round(t * 100)) > 1e-6,
  )
    ? 3
    : 2;
  return {
    from,
    to,
    ticks,
    yMax,
    digits,
    xTicks: timeTicks(from, to, hours),
    lines: lines.map((line) => {
      const runs: [number, number][][] = [];
      let open = false;
      for (const p of line.points) {
        if (!inside(p)) {
          // A gap ends the run; points before the window are skipped, not gaps.
          if (p.at >= from) open = false;
          continue;
        }
        const point: [number, number] = [
          (p.at - from) / (to - from),
          Math.min(p.score, yMax) / yMax,
        ];
        if (open) runs[runs.length - 1].push(point);
        else runs.push([point]);
        open = true;
      }
      const last = runs.length ? runs[runs.length - 1].at(-1) : null;
      const now = liveOf(line.id);
      return {
        id: line.id,
        runs,
        last: last ?? null,
        live: now === null ? null : now / yMax,
      };
    }),
  };
}
