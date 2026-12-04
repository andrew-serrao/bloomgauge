// Overview's first-token row under the CPU, GPU and power graph (Andrew, Oct 20, for 1.63).
// "mac" is Darkbloom's smoothed first-content latency for this Mac (needs the Darkbloom
// sign-in; one value per Mac). "net" is Darkbloom's estimate for the Mac's model (public
// capacity feed). Both are Darkbloom's numbers, not timings BloomGauge took itself.

export type Sample = [at: number, ms: number];
export type FirstTokenData = {
  model: string | null;
  from: number;
  to: number;
  mac: Sample[];
  net: Sample[];
};

/** A reading older than this is not shown as current. */
export const FRESH_SECONDS = 600;

const finite = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);
const samples = (v: unknown): v is Sample[] =>
  Array.isArray(v) &&
  v.every(
    (s) =>
      Array.isArray(s) &&
      s.length === 2 &&
      finite(s[0]) &&
      finite(s[1]) &&
      s[1] > 0,
  );

export function validFirstToken(d: unknown): d is FirstTokenData {
  const r = d as FirstTokenData | null;
  return (
    !!r &&
    typeof r === 'object' &&
    (r.model === null || typeof r.model === 'string') &&
    finite(r.from) &&
    finite(r.to) &&
    samples(r.mac) &&
    samples(r.net)
  );
}

/** The newest sample's value, or null with none or one older than FRESH_SECONDS. */
export function current(series: Sample[], now: number): number | null {
  const last = series[series.length - 1];
  return last && now - last[0] <= FRESH_SECONDS ? last[1] : null;
}

/** "240 ms" under a second, "1.2 s" above. */
export function ms(value: number): string {
  return value >= 1000
    ? `${(value / 1000).toFixed(1)} s`
    : `${Math.round(value)} ms`;
}

/** SVG points for one series on a shared time and value scale, newest at the right. A gap of
 * more than 5 minutes starts a new segment, so a line never joins readings across it. */
export function segments(
  series: Sample[],
  from: number,
  to: number,
  hi: number,
  width: number,
  height: number,
  pad = 3,
): string[] {
  const result: string[] = [];
  let line: string[] = [];
  let previous: number | null = null;
  const span = Math.max(1, to - from);
  for (const [at, value] of series) {
    if (at < from || at > to) continue;
    if (previous !== null && at - previous > 300) {
      if (line.length > 1) result.push(line.join(' '));
      line = [];
    }
    const x = ((at - from) / span) * width;
    const y = height - pad - Math.min(1, value / hi) * (height - 2 * pad);
    line.push(`${x.toFixed(1)},${y.toFixed(1)}`);
    previous = at;
  }
  if (line.length > 1) result.push(line.join(' '));
  return result;
}

/** The top of the shared scale: the highest reading with 15% room. */
export function scaleMax(...all: Sample[][]): number {
  const top = Math.max(0, ...all.flatMap((s) => s.map((p) => p[1])));
  return Math.max(50, top * 1.15);
}
