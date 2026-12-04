/**
 * Pay at each load, estimated (Andrew, Oct 20: "Is there any better way to calculate the
 * projected earnings/hr at different loads? ... lets go at this from first principles").
 *
 * The 1.62 table showed each band's own average, so a band this Mac saw for an hour or two read
 * whatever those hours paid (Qwen 3.8: 16¢ at load 1 to 1.5, then 10¢ at 1.5 to 2). From the
 * public data (bloomgauge/analysis-redesign/pay-by-load/findings.md): Darkbloom hands each
 * request to the Mac that will finish it first, so a Mac's pay climbs with load while faster
 * Macs absorb the work, then flattens at what the Mac itself can produce. The estimate:
 *
 *   pay(load) = min(ceiling, ratio x class(load))
 *
 *   class    the line of best fit through the public numbers for Macs like this one, every
 *            band of the last 31 days at once (lib/analysis-compare fitCurve), with the
 *            Manager's own curve as the assumption under it: dense where one band is thin.
 *   ratio    this Mac's own paid numbers against that line, over every band it has numbers
 *            in, once that is MIN_RATIO_HOURS; else 1. Kept within RATIO_RANGE, wide: the
 *            1.61 checks saw 0.6 to 2.3 by model, and the public rows count idle and
 *            self-signed Macs, so a busy Mac can run well above its class (Oct 20 sample: 2 of
 *            the 3 M5 Pro 48 GB Macs with Qwen 3.8 loaded were self-signed).
 *   ceiling  the most this Mac makes on the model when requests keep it busy: its busiest
 *            ten-minute stretches (every minute with output, the PEAK_PERCENTILE of them) as
 *            output tokens an hour, at the list price, with prompt tokens at the network's
 *            average per output token. Never below a firm number this Mac measured.
 *
 * No React in here, so it runs under `node --test`.
 */
import { percentile } from './hero-traffic';
import { trafficRate } from './traffic-pulse';

/** Own hours against the public line before the estimate is scaled to this Mac. */
export const MIN_RATIO_HOURS = 5;
export const RATIO_RANGE = [0.2, 5] as const;
/** A busy stretch: ten minutes of one session, every one of them with output. */
export const STRETCH_SECONDS = 600;
export const STRETCH_MIN_READINGS = 8;
/** The ceiling needs this many busy stretches (an hour of them)... */
export const PEAK_MIN_STRETCHES = 6;
/** ...and is this percentile of their output rates: the busiest, not one lucky stretch. */
export const PEAK_PERCENTILE = 0.9;
/** How far back, in requests of how long (the collector answers 600 one-minute points). */
export const PEAK_HISTORY_SECONDS = 30 * 86400;
export const PEAK_CHUNK_SECONDS = 10 * 3600;
export const PEAK_REFRESH_SECONDS = 86400;
export const PEAKS_STORAGE_KEY = 'bloomgauge.pay-peaks.v1';

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

// -- This Mac's busiest stretches ---------------------------------------------------------------

/**
 * One traffic-history answer's busy stretches, added to `into` as output tokens a minute per
 * model. Only sessions with one model count (two loaded at once share the Mac). A stretch is a
 * session's UTC ten minutes with at least STRETCH_MIN_READINGS readings, all above 0; its rate
 * is their mean. The first reading of a session or after a hole is left out, as the gauge's
 * top does (lib/hero-traffic collectTopReadings: that minute can read high).
 */
export function collectStretches(
  answer: unknown,
  into: Map<string, number[]>,
): void {
  const data = answer as { samples?: unknown; sessions?: unknown } | null;
  if (!Array.isArray(data?.samples)) return;
  const model = new Map<number, string>();
  if (Array.isArray(data.sessions))
    for (const s of data.sessions) {
      const id = (s as { id?: unknown })?.id;
      const models = (s as { models?: unknown })?.models;
      const list = Array.isArray(models)
        ? [...new Set(models.filter((m) => typeof m === 'string' && m))]
        : [];
      if (typeof id === 'number' && list.length === 1) model.set(id, list[0]);
    }
  const samples = data.samples
    .map((s) => s as { at?: unknown; rate60?: unknown; sessionId?: unknown })
    .filter(
      (s): s is { at: number; rate60?: unknown; sessionId: number } =>
        finite(s?.at) && typeof s.sessionId === 'number',
    )
    .sort((a, b) => a.at - b.at);
  const stretches = new Map<
    string,
    { model: string; rates: number[]; idle: boolean }
  >();
  const reading = new Map<number, boolean>();
  for (const s of samples) {
    const rate = trafficRate(s.rate60 as number);
    const after = reading.get(s.sessionId) ?? false;
    reading.set(s.sessionId, rate != null);
    const id = model.get(s.sessionId);
    if (!id || rate == null || !after) continue;
    const key = `${s.sessionId}:${Math.floor(s.at / STRETCH_SECONDS)}`;
    const stretch = stretches.get(key) ?? { model: id, rates: [], idle: false };
    if (rate > 0) stretch.rates.push(rate * 60);
    else stretch.idle = true;
    stretches.set(key, stretch);
  }
  for (const { model: id, rates, idle } of stretches.values()) {
    if (idle || rates.length < STRETCH_MIN_READINGS) continue;
    const mean = rates.reduce((a, b) => a + b, 0) / rates.length;
    const list = into.get(id);
    if (list) list.push(mean);
    else into.set(id, [mean]);
  }
}

/** Each model's peak, output tokens a minute; a model with under PEAK_MIN_STRETCHES has none. */
export function modelPeaks(
  stretches: ReadonlyMap<string, readonly number[]>,
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [id, rates] of stretches)
    if (rates.length >= PEAK_MIN_STRETCHES) {
      const p = percentile(rates, PEAK_PERCENTILE);
      if (p != null && p > 0) out[id] = p;
    }
  return out;
}

type Fetch = (
  url: string,
  init?: { signal?: AbortSignal },
) => Promise<{ ok: boolean; json(): Promise<unknown> }>;

/** The last 30 days in 10-hour requests, one after another, as each model's peak; null when no
 * answer came (retry later). Never throws. */
export async function loadModelPeaks(
  fetchFn: Fetch,
  now: number,
  signal?: AbortSignal,
): Promise<Record<string, number> | null> {
  const stretches = new Map<string, number[]>();
  let answered = 0;
  for (
    let from = now - PEAK_HISTORY_SECONDS;
    from < now;
    from += PEAK_CHUNK_SECONDS
  ) {
    if (signal?.aborted) return null;
    try {
      const response = await fetchFn(
        `/api/traffic-history?metric=tokens&scope=models&from=${from}&to=${Math.min(now, from + PEAK_CHUNK_SECONDS)}`,
        { signal },
      );
      if (!response.ok) continue;
      collectStretches(await response.json(), stretches);
      answered++;
    } catch {
      if (signal?.aborted) return null;
    }
  }
  return answered ? modelPeaks(stretches) : null;
}

export type StoredPeaks = { at: number; peaks: Record<string, number> };

/** The kept peaks, or null when none, unreadable or malformed. Never throws. */
export function readStoredPeaks(
  storage: Pick<Storage, 'getItem'> | null | undefined,
): StoredPeaks | null {
  try {
    const value = JSON.parse(storage?.getItem(PEAKS_STORAGE_KEY) ?? 'null') as {
      at?: unknown;
      peaks?: unknown;
    } | null;
    if (!value || !finite(value.at)) return null;
    if (
      !value.peaks ||
      typeof value.peaks !== 'object' ||
      Array.isArray(value.peaks)
    )
      return null;
    const peaks: Record<string, number> = {};
    for (const [id, p] of Object.entries(value.peaks))
      if (finite(p) && p > 0) peaks[id] = p;
    return { at: value.at, peaks };
  } catch {
    return null;
  }
}

export function writeStoredPeaks(
  storage: Pick<Storage, 'setItem'> | null | undefined,
  value: StoredPeaks,
): void {
  try {
    storage?.setItem(PEAKS_STORAGE_KEY, JSON.stringify(value));
  } catch {}
}

export const peaksDue = (stored: StoredPeaks | null, now: number) =>
  !stored || !(now - stored.at < PEAK_REFRESH_SECONDS);

// -- The ceiling ---------------------------------------------------------------------------------

export type Ceiling = {
  usd: number;
  /** Output tokens a minute at the peak; null when a measured number set it. */
  perMinute: number | null;
  /** Prompt tokens counted per output token. */
  promptPerOutput: number;
};

/** Dollars an hour at `perMinute` output tokens, with `promptPerOutput` prompt tokens each, at
 * list prices in USD per million. Null without all of them. */
export function ceilingUSD(
  perMinute: number | null | undefined,
  inputUSDPerMillion: number | null | undefined,
  outputUSDPerMillion: number | null | undefined,
  promptPerOutput: number | null | undefined,
): number | null {
  if (
    !finite(perMinute) ||
    perMinute <= 0 ||
    !finite(inputUSDPerMillion) ||
    !finite(outputUSDPerMillion) ||
    !finite(promptPerOutput) ||
    promptPerOutput < 0
  )
    return null;
  return (
    (perMinute *
      60 *
      (outputUSDPerMillion + promptPerOutput * inputUSDPerMillion)) /
    1e6
  );
}

/** Prompt tokens per output token over the network's last day (the hosted file prices prompts
 * the same way); null when the day is unknown. */
export function promptPerOutput(
  day:
    | { promptTokens: number | null; outputTokens: number | null }
    | null
    | undefined,
): number | null {
  const p = day?.promptTokens,
    o = day?.outputTokens;
  return finite(p) && finite(o) && o > 0 && p >= 0 ? p / o : null;
}

// -- The estimate --------------------------------------------------------------------------------

export type Ratio = { value: number; hours: number };

/**
 * This Mac against the public line: its paid dollars over what the line says for the same
 * hours, across every band with a number. `bins` are [half-hours, $/h], `line(bin)` the line at
 * the band. Null under MIN_RATIO_HOURS or when the line has nothing to compare.
 */
export function ownRatio(
  bins: readonly (readonly [number, number | null])[] | undefined,
  line: (bin: number) => number | null,
): Ratio | null {
  let paid = 0,
    expected = 0,
    halfHours = 0;
  (bins ?? []).forEach(([count, usd], bin) => {
    const at = line(bin);
    if (!(count > 0) || !finite(usd) || usd < 0 || !finite(at) || !(at > 0))
      return;
    paid += usd * count;
    expected += at * count;
    halfHours += count;
  });
  const hours = halfHours / 2;
  if (hours < MIN_RATIO_HOURS || !(expected > 0)) return null;
  const [lo, hi] = RATIO_RANGE;
  return { value: Math.min(hi, Math.max(lo, paid / expected)), hours };
}

export type Estimate = {
  /** The public line at a load, $/h; null where it has nothing. */
  line: (load: number) => number | null;
  /** What the line was fitted on: public numbers (with the Manager's curve under them), or
   * the Manager's curve alone when Macs like yours have none for the model. */
  from: 'public' | 'manager';
  ratio: Ratio | null;
  ceiling: Ceiling | null;
};

/** The estimate at a load: the line, scaled to this Mac, never above the ceiling. */
export function estimateAt(
  e: Estimate | null | undefined,
  load: number,
): number | null {
  if (!e) return null;
  const at = e.line(load);
  if (!finite(at) || at < 0) return null;
  const scaled = at * (e.ratio?.value ?? 1);
  return e.ceiling ? Math.min(scaled, e.ceiling.usd) : scaled;
}

/** Whether the ceiling, not the line, sets the estimate at a load. */
export function capped(e: Estimate | null | undefined, load: number): boolean {
  if (!e?.ceiling) return false;
  const at = e.line(load);
  return finite(at) && at * (e.ratio?.value ?? 1) > e.ceiling.usd;
}
