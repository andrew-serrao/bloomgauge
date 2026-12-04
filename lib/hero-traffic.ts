// The hero's second meter: output tokens per minute on this Mac (Andrew, Oct 6: "a good
// second indicator of request traffic"), read from the same traffic window as More →
// Throughput (lib/traffic-pulse: the 60-second rolling tokens/s), as a per-minute figure
// on its own gauge with an hour-long graph under it. Nothing new is collected: the graph is
// the last hour of the same readings across every session (a model switch starts a new
// provider session; the line runs through it and marks it), seeded from
// /api/traffic-history?scope=models and then fed by each snapshot.
import { trafficRate, type TrafficPulseData } from './traffic-pulse';

/** Tokens per hour as words (Andrew, Oct 6 round 4: tokens per hour, next to ¢ per hour,
 * on the one gauge): the reading keeps its digits under 100k ("12,240"); an axis or a dial
 * end (`compact`) says "24k" / "12.5k" from 1,000 up; a million and up is "1M" / "1.5M", never
 * "1000k" (the 1.62 review). Never a decimal on a big number. */
export function tokensPerHourLabel(perHour: number, compact = false): string {
  if (!Number.isFinite(perHour) || perHour <= 0) return '0';
  if (perHour < (compact ? 1000 : 100000))
    return Math.round(perHour).toLocaleString('en-US');
  const short = (v: number) =>
    v >= 100 ? Math.round(v) : Math.round(v * 10) / 10;
  const k = perHour / 1000;
  return Math.round(k) < 1000 ? `${short(k)}k` : `${short(perHour / 1e6)}M`;
}

/** The window the meter reads: the 60 s rolling rate, as the Throughput meter's default. */
export const HERO_TRAFFIC_WINDOW = '60';
/** The graph's span: the last hour (Andrew, Oct 6 round 2: the sparkline showed too little). */
export const SPARKLINE_SECONDS = 60 * 60;
/** The graph refreshes its seed this often while live, so a switch's samples and any gap
 * the page missed (asleep, reconnecting) fill in. */
export const RESEED_SECONDS = 5 * 60;
/** After a failed seed (an error, a non-OK answer), the next try waits this long: never a
 * retry on every 3-second poll (adversary, Oct 6). */
export const SEED_RETRY_SECONDS = 30;

/** When the seed was last attempted, for which session. */
export type SeedRecord = { session: number | null; at: number };

/** Whether to fetch the seed now: never attempted, a different session, or the last attempt
 * older than the reseed interval. An attempt in flight counts as made (it is recorded
 * before the fetch), so a slow answer is never abandoned for a retry. */
export function seedDue(
  record: SeedRecord | null,
  session: number | null,
  now: number,
  reseed = RESEED_SECONDS,
): boolean {
  return !record || record.session !== session || now - record.at >= reseed;
}

/** The record to keep after a failed attempt: due again after the retry wait. */
export function seedRetry(
  session: number | null,
  now: number,
  reseed = RESEED_SECONDS,
  retry = SEED_RETRY_SECONDS,
): SeedRecord {
  return { session, at: now - reseed + retry };
}

type Fetch = (
  url: string,
  init?: { signal?: AbortSignal },
) => Promise<{ ok: boolean; json(): Promise<unknown> }>;

/** The last hour's readings (scope=models: the collector answers for this Mac's sessions,
 * never a client-chosen one), or null when the answer failed. Never throws. (The gauge's
 * top no longer reads the last 24 h: loadModelTops.) */
export async function loadTrafficSeed(
  fetchFn: Fetch,
  now: number,
  signal?: AbortSignal,
): Promise<TrafficPoint[] | null> {
  try {
    const response = await fetchFn(
      `/api/traffic-history?metric=tokens&scope=models&from=${now - SPARKLINE_SECONDS}&to=${now}`,
      { signal },
    );
    return response.ok ? seedPoints(await response.json()) : null;
  } catch {
    return null;
  }
}

export type TrafficPoint = {
  at: number;
  rate: number | null;
  /** The models serving at this reading (the switch marks come from changes in it). */
  models?: readonly string[];
};

/** Output tokens per minute now, or null when the counter isn't live (never 0 for "no
 * reading"). `connected`: the page has a fresh snapshot. */
export function tokensPerMinute(
  traffic: TrafficPulseData | undefined,
  connected: boolean,
): number | null {
  if (!connected || !traffic || traffic.status !== 'live') return null;
  const perSecond = trafficRate(
    traffic.windows[HERO_TRAFFIC_WINDOW]?.tokensPerSecond,
  );
  return perSecond == null ? null : perSecond * 60;
}

/** The meter's words under the number. */
export function trafficState(
  traffic: TrafficPulseData | undefined,
  connected: boolean,
  paused: boolean,
): string {
  if (paused) return 'View paused';
  if (!connected) return 'Reconnecting';
  if (traffic?.status === 'live') return 'Output tokens';
  if (traffic?.status === 'warming') return 'Building a reading';
  return 'Waiting for output tokens';
}

const modelList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((m): m is string => typeof m === 'string' && m.length > 0)
    : [];

/**
 * /api/traffic-history?scope=models samples ({at, rate60} tokens/s, each with its sessionId)
 * as graph points (tokens/min), every session in the span, each point carrying its session's
 * models from the `sessions` list. A plain (one-session) answer reads the same way, without
 * models.
 */
export function seedPoints(value: unknown): TrafficPoint[] {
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
    if (typeof at !== 'number' || !Number.isFinite(at)) continue;
    const rate = trafficRate((s as { rate60?: unknown }).rate60 as number);
    const session = (s as { sessionId?: unknown }).sessionId;
    const known = typeof session === 'number' ? models.get(session) : undefined;
    points.push({
      at,
      rate: rate == null ? null : rate * 60,
      ...(known?.length ? { models: known } : {}),
    });
  }
  return points.sort((a, b) => a.at - b.at);
}

/** One more live reading, keeping the last `keep` seconds; a reading at the same second
 * as the last one replaces nothing (snapshots repeat until the counter moves). A new session
 * never clears the line: the models travel with the point and mark the switch. */
export function appendPoint(
  points: readonly TrafficPoint[],
  at: number,
  rate: number | null,
  keep = SPARKLINE_SECONDS,
  models?: readonly string[],
): TrafficPoint[] {
  if (!Number.isFinite(at)) return [...points];
  const last = points[points.length - 1];
  if (last && at <= last.at) return [...points];
  const next = [...points, { at, rate, ...(models?.length ? { models } : {}) }];
  const cutoff = at - keep;
  const start = next.findIndex((p) => p.at >= cutoff);
  return start > 0 ? next.slice(start) : next;
}

/** Seeded history under the live readings that came in while it loaded: live points after
 * the seed's last reading stay, earlier ones are the seed's (the same samples, bucketed). */
export function mergeSeed(
  seed: readonly TrafficPoint[],
  live: readonly TrafficPoint[],
  keep = SPARKLINE_SECONDS,
): TrafficPoint[] {
  return live.reduce<TrafficPoint[]>(
    (all, p) => appendPoint(all, p.at, p.rate, keep, p.models),
    [...seed],
  );
}

export type SwitchMark = { at: number; models: readonly string[] };

/** Where the serving model changed within the last `seconds` ending at `end`: each point
 * whose models differ from the previous reading that had any. The hour's first model has no
 * mark (nothing to change from). */
export function switchMarks(
  points: readonly TrafficPoint[],
  end: number,
  seconds = SPARKLINE_SECONDS,
): SwitchMark[] {
  const marks: SwitchMark[] = [];
  let previous: string | null = null;
  for (const p of points) {
    if (!p.models?.length || p.at > end) continue;
    const key = [...p.models].sort().join('|');
    if (previous != null && key !== previous && p.at >= end - seconds)
      marks.push({ at: p.at, models: p.models });
    previous = key;
  }
  return marks;
}

export type SwitchLabel = SwitchMark & {
  /** Percent of the graph's width. */
  x: number;
  /** 0 or 1: a switch within a quarter of the width of the previous one takes the second
   * row, so two quick switches never write over each other. */
  row: number;
};

/** The marks' labels: where each sits, and which of two rows it takes. */
export function switchLabels(
  marks: readonly SwitchMark[],
  end: number,
  seconds = SPARKLINE_SECONDS,
): SwitchLabel[] {
  const labels: SwitchLabel[] = [];
  for (const mark of marks) {
    const x = graphX(mark.at, end, seconds);
    if (x == null) continue;
    const previous = labels[labels.length - 1];
    const row = previous && x - previous.x < 25 ? 1 - previous.row : 0;
    labels.push({ ...mark, x, row });
  }
  return labels;
}

/** The next "nice" step (1 · 1.5 · 2 · 2.5 · 3 · 4 · 5 · 6 · 8 × a power of ten) at or above
 * `peak`, never below 100 tokens/min: a typical 2,170/min reads 0–2,500, not 0–5,000, so a
 * normal rate sits well up the dial (BK Onboarding, Oct 6). */
export function niceCeiling(peak: number): number {
  if (!(peak > 100)) return 100;
  const magnitude = 10 ** Math.floor(Math.log10(peak));
  for (const step of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10])
    if (peak <= step * magnitude) return step * magnitude;
  return 10 * magnitude;
}

/** The q-th (0…1) percentile of `values` (nearest rank), null when empty. */
export function percentile(values: readonly number[], q: number): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const rank = Math.min(sorted.length - 1, Math.max(0, Math.ceil(q * sorted.length) - 1));
  return sorted[rank];
}

// The gauge's and graph's top (Andrew, Oct 7: "no need to stretch out dynamically on the
// pulse meter. Should just have a max that is near the top of what the model(s) that each
// provider is running could realistically hit"). Before, the top grew to the shown hour's
// peak: one request that finished ~33k tokens at once (14:59, Oct 7; the daemon counts a
// request's tokens when it completes) read 2.0M tokens/hour for a minute and stretched the
// dial and the graph to 2,400k under a 129k reading. Now each model has a fixed top on this
// Mac, from its own last 30 days, held for the session (useHeroTraffic).

/** How far back a model's own top reads. */
export const TOP_HISTORY_SECONDS = 30 * 24 * 60 * 60;
/** One request's span: 10 h, which the collector answers in 60-second buckets (its 600-point
 * budget), so each reading is one minute's rate, as the meter reads it. */
export const TOP_CHUNK_SECONDS = 10 * 60 * 60;
/** The top is this percentile of the model's working minutes (readings above 0), rounded up
 * (niceCeiling): a lump like the one above is a handful of minutes in a month and never sets
 * it. Gemma 4 26B on Andrew's M5 Pro, Oct 7: 286k/h → a 300k top. */
export const TOP_PERCENTILE = 0.99;
/** Working minutes a model needs (an hour) before its own history sets its top. */
export const TOP_MIN_READINGS = 60;
/** The tops are read again after this long (they're kept in the browser in between). */
export const TOP_REFRESH_SECONDS = 24 * 60 * 60;
/** After a failed read, the next try waits this long. */
export const TOP_RETRY_SECONDS = 5 * 60;

/** One key per set of serving models: a model alone is its own id; a pair is "a|b". */
export function modelSetKey(models: readonly string[] | undefined): string {
  return [...new Set(models ?? [])].filter(Boolean).sort().join('|');
}

/**
 * One history answer's working minutes, added to `into` by model set: each session's
 * readings above 0, leaving out the first reading after the session starts or after a hole
 * (a restart, a pause): the collector's 60-second window can be as short as 20 s there, so
 * that minute can read high. Unread (null) samples are holes.
 */
export function collectTopReadings(
  answer: unknown,
  into: Map<string, number[]>,
): void {
  const data = answer as { samples?: unknown; sessions?: unknown } | null;
  if (!Array.isArray(data?.samples)) return;
  const keys = new Map<number, string>();
  if (Array.isArray(data.sessions))
    for (const s of data.sessions) {
      const id = (s as { id?: unknown })?.id;
      const key = modelSetKey(modelList((s as { models?: unknown })?.models));
      if (typeof id === 'number' && key) keys.set(id, key);
    }
  const samples = data.samples
    .map((s) => s as { at?: unknown; rate60?: unknown; sessionId?: unknown })
    .filter(
      (s): s is { at: number; rate60?: unknown; sessionId: number } =>
        typeof s?.at === 'number' &&
        Number.isFinite(s.at) &&
        typeof s.sessionId === 'number',
    )
    .sort((a, b) => a.at - b.at);
  const reading = new Map<number, boolean>();
  for (const s of samples) {
    const rate = trafficRate(s.rate60 as number);
    const after = reading.get(s.sessionId) ?? false;
    reading.set(s.sessionId, rate != null);
    const key = keys.get(s.sessionId);
    if (rate == null || !after || !key || !(rate > 0)) continue;
    const list = into.get(key);
    if (list) list.push(rate * 60);
    else into.set(key, [rate * 60]);
  }
}

/** Each model set's top (tokens per minute) from its working minutes: the 99th percentile,
 * rounded up; a set with under an hour of them has none (its nominal top stands in). */
export function modelTops(
  readings: ReadonlyMap<string, readonly number[]>,
): Record<string, number> {
  const tops: Record<string, number> = {};
  for (const [key, values] of readings)
    if (values.length >= TOP_MIN_READINGS)
      tops[key] = niceCeiling(percentile(values, TOP_PERCENTILE) ?? 0);
  return tops;
}

/** The last 30 days in 10-hour requests, one after another (each a quick read for the
 * collector), as every model set's top; null when no answer came (retry later). Never
 * throws. */
export async function loadModelTops(
  fetchFn: Fetch,
  now: number,
  signal?: AbortSignal,
): Promise<Record<string, number> | null> {
  const readings = new Map<string, number[]>();
  let answered = 0;
  for (
    let from = now - TOP_HISTORY_SECONDS;
    from < now;
    from += TOP_CHUNK_SECONDS
  ) {
    if (signal?.aborted) return null;
    try {
      const response = await fetchFn(
        `/api/traffic-history?metric=tokens&scope=models&from=${from}&to=${Math.min(now, from + TOP_CHUNK_SECONDS)}`,
        { signal },
      );
      if (!response.ok) continue;
      collectTopReadings(await response.json(), readings);
      answered++;
    } catch {
      if (signal?.aborted) return null;
    }
  }
  return answered ? modelTops(readings) : null;
}

/** A model's nominal decode speed for one request on a recent Apple Silicon Mac, tokens per
 * second, by family and size (a mixture-of-experts model decodes at its active size): the top
 * before this Mac has an hour of the model's own working minutes. Rough on purpose; the
 * model's own history replaces it within its first working hour. */
const NOMINAL_SPEEDS: readonly (readonly [RegExp, number])[] = [
  [/gemma-4-26b/i, 70],
  [/gpt-oss-20b/i, 80],
  [/nemotron.*lightning/i, 80],
  [/a3b|a4b/i, 70],
  [/(^|[^0-9.])9b/i, 55],
  [/27b|32b/i, 25],
];
/** An unlisted model's nominal speed, tokens per second. */
export const NOMINAL_SPEED_DEFAULT = 40;
/** Requests a Mac typically serves at once. */
export const TYPICAL_CONCURRENCY = 2;

/** A model's nominal top, tokens per minute: speed × 60 × typical concurrency, rounded up
 * (Gemma 4 26B: 70 × 60 × 2 = 8,400/min → 10,000, 600k/h). */
export function nominalTop(model: string): number {
  const speed =
    NOMINAL_SPEEDS.find(([pattern]) => pattern.test(model))?.[1] ??
    NOMINAL_SPEED_DEFAULT;
  return niceCeiling(speed * 60 * TYPICAL_CONCURRENCY);
}

/**
 * The gauge's and graph's top for the serving model(s), tokens per minute: each model's own
 * top on this Mac (`tops`, from loadModelTops), or its nominal top before it has one; with
 * several models loaded, the largest, and a pair's own history counts too. With no model
 * serving, the unlisted model's nominal top.
 */
export function fixedTop(
  models: readonly string[] | undefined,
  tops: Readonly<Record<string, number>> | null | undefined,
): number {
  const own = (key: string) => {
    const value = tops?.[key];
    return typeof value === 'number' && Number.isFinite(value) && value > 0
      ? value
      : null;
  };
  const list = modelSetKey(models).split('|').filter(Boolean);
  if (!list.length) return nominalTop('');
  const candidates = list.map((m) => own(m) ?? nominalTop(m));
  const pair = list.length > 1 ? own(modelSetKey(list)) : null;
  if (pair != null) candidates.push(pair);
  return Math.max(...candidates);
}

/** The tops as kept in the browser between visits. */
export type StoredTops = { at: number; tops: Record<string, number> };
export const TOPS_STORAGE_KEY = 'bloomgauge.traffic-tops.v1';

/** The kept tops, or null when none, unreadable or malformed. Never throws. */
export function readStoredTops(
  storage: Pick<Storage, 'getItem'> | null | undefined,
): StoredTops | null {
  try {
    const value = JSON.parse(storage?.getItem(TOPS_STORAGE_KEY) ?? 'null') as {
      at?: unknown;
      tops?: unknown;
    } | null;
    if (!value || typeof value.at !== 'number' || !Number.isFinite(value.at)) return null;
    if (!value.tops || typeof value.tops !== 'object' || Array.isArray(value.tops))
      return null;
    const tops: Record<string, number> = {};
    for (const [key, top] of Object.entries(value.tops))
      if (typeof top === 'number' && Number.isFinite(top) && top > 0) tops[key] = top;
    return { at: value.at, tops };
  } catch {
    return null;
  }
}

/** Keeps the tops (a full or blocked storage is ignored). */
export function writeStoredTops(
  storage: Pick<Storage, 'setItem'> | null | undefined,
  value: StoredTops,
): void {
  try {
    storage?.setItem(TOPS_STORAGE_KEY, JSON.stringify(value));
  } catch {}
}

/** Whether to read the tops again: none kept, or kept a day ago or more. */
export function topsDue(stored: StoredTops | null, now: number): boolean {
  return !stored || !(now - stored.at < TOP_REFRESH_SECONDS);
}

export type ClippedRun = {
  /** Percent of the graph's width, at the run's highest reading. */
  x: number;
  peak: number;
};

/** Each run of readings above the graph's top, as one ▲ at its highest point. */
export function clippedRuns(
  points: readonly TrafficPoint[],
  end: number,
  scale: number,
  seconds = SPARKLINE_SECONDS,
): ClippedRun[] {
  const runs: ClippedRun[] = [];
  let current: { at: number; peak: number } | null = null;
  const close = () => {
    if (!current) return;
    const x = graphX(current.at, end, seconds);
    if (x != null) runs.push({ x, peak: current.peak });
    current = null;
  };
  for (const p of points) {
    if (p.at < end - seconds || p.at > end) continue;
    if (p.rate != null && p.rate > scale) {
      if (!current || p.rate > current.peak) current = { at: p.at, peak: p.rate };
    } else close();
  }
  close();
  // Runs closer than 3% of the width read as one spike: one ▲, at the higher peak.
  const merged: ClippedRun[] = [];
  for (const run of runs) {
    const last = merged[merged.length - 1];
    if (last && run.x - last.x < 3) {
      if (run.peak > last.peak) merged[merged.length - 1] = run;
    } else merged.push(run);
  }
  return merged;
}

/** A vendor's name in front of a model's ("Nvidia Nemotron 3.5" → "Nemotron 3.5") is
 * dropped from the graph's switch labels, which have little room. */
export function dropVendor(name: string): string {
  return name.replace(/^(Nvidia|Google|Meta|Microsoft|Alibaba) (?=\S)/, '');
}

/** The needle's travel for a reading on a gauge whose top is `scale`: 0…1, null unread. */
export function gaugeFraction(
  rate: number | null,
  scale: number,
): number | null {
  if (rate == null || !(scale > 0)) return null;
  return Math.max(0, Math.min(1, rate / scale));
}

/** The graph's SVG path (`M … L …`), each gap in the readings a break in the line, drawn
 * over the last `seconds` ending at `end`, from 0 at the bottom to `ceiling` (the hour's
 * scale; its own peak when none is given) at the top. Empty when fewer than two readings
 * exist. `overflow` (the ¢/h line, beta 57): a reading above the top runs out of the plot (the
 * plot clips it; drawn up to OVERFLOW_ROOM × the top) instead of flat along the top edge; the
 * graph marks it with a ▲. */
export const OVERFLOW_ROOM = 1.5;
export function sparklinePath(
  points: readonly TrafficPoint[],
  width: number,
  height: number,
  end: number,
  seconds = SPARKLINE_SECONDS,
  ceiling?: number,
  overflow = false,
): { d: string; max: number } {
  const live = points.filter(
    (p) => p.rate != null && p.at >= end - seconds && p.at <= end,
  );
  if (live.length < 2) return { d: '', max: 0 };
  const max =
    ceiling != null && ceiling > 0
      ? ceiling
      : Math.max(1, ...live.map((p) => p.rate as number));
  const pad = 1.5;
  const x = (at: number) => ((at - (end - seconds)) / seconds) * width;
  const y = (rate: number) =>
    height -
    pad -
    (Math.min(rate, overflow ? max * OVERFLOW_ROOM : max) / max) * (height - 2 * pad);
  let d = '';
  let previous: TrafficPoint | null = null;
  for (const p of live) {
    // A hole longer than two minutes breaks the line rather than bridging it.
    const move = !previous || p.at - previous.at > 120;
    d += `${move ? 'M' : 'L'}${x(p.at).toFixed(1)} ${y(p.rate as number).toFixed(1)}`;
    previous = p;
  }
  return { d, max };
}

/** Where a time sits on the graph, 0…100 (percent of its width), null outside the span. */
export function graphX(
  at: number,
  end: number,
  seconds = SPARKLINE_SECONDS,
): number | null {
  if (!Number.isFinite(at) || at < end - seconds || at > end) return null;
  return ((at - (end - seconds)) / seconds) * 100;
}

/** The newest reading on the line: where the "now" dot sits (percent of width and height
 * from the top), null without a live reading in the span. */
export function graphNow(
  points: readonly TrafficPoint[],
  end: number,
  scale: number,
  seconds = SPARKLINE_SECONDS,
): { x: number; y: number; rate: number } | null {
  for (let i = points.length - 1; i >= 0; i--) {
    const p = points[i];
    if (p.rate == null) continue;
    const x = graphX(p.at, end, seconds);
    // A reading older than the line's own hole rule (two minutes) is not "now".
    if (x == null || end - p.at > 120) return null;
    const fraction = gaugeFraction(p.rate, scale) ?? 0;
    return { x, y: (1 - fraction) * 100, rate: p.rate };
  }
  return null;
}
