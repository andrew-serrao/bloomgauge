// Log scale for charts whose readings include zeros (the Model demand chart, Earnings →
// Overview). A plain log axis can't draw 0, so this is a symmetric log: log10(1 + v / c) is
// linear from 0 up to `c` and logarithmic above it. A zero is drawn on the axis's own 0 line
// instead of being dropped or lifted to a made-up floor, and ticks are labelled with the real
// values at their real places.

export type LogScale = {
  /** Where the log part starts: a power of ten at or below the smallest reading. */
  constant: number;
  /** A reading's height on the chart; null for a missing one (a gap, as on the linear chart). */
  toChart: (value: unknown) => number | null;
  /** The reading at a chart height, for axis labels and tooltips. */
  fromChart: (y: number) => number;
  /** Chart heights of 0, then each power of ten from 10 × `constant` to the first at or above
   * the largest reading. */
  ticks: number[];
  top: number;
};

/** Below a thousandth of a request the log part would only spread out rounding noise. */
const SMALLEST = -3;

export function logScale(values: Iterable<unknown>): LogScale {
  let low = Infinity;
  let high = 0;
  for (const v of values)
    if (typeof v === 'number' && Number.isFinite(v) && v > 0) {
      low = Math.min(low, v);
      high = Math.max(high, v);
    }
  const first = Number.isFinite(low)
    ? Math.max(SMALLEST, Math.floor(Math.log10(low)))
    : 0;
  const constant = 10 ** first;
  const toChart = (value: unknown) =>
    typeof value === 'number' && Number.isFinite(value)
      ? Math.sign(value) * Math.log10(1 + Math.abs(value) / constant)
      : null;
  const fromChart = (y: number) =>
    Math.sign(y) * constant * (10 ** Math.abs(y) - 1);
  // Labels start a decade above `constant`: 0 to `constant` is a third of a step, so a label
  // there crowded 0's and the chart dropped one. From 10 × `constant`, each step is about the
  // same height, 0 included; smaller readings sit between 0 and the first label.
  const ticks = [0];
  for (let e = first + 1; ; e++) {
    ticks.push(toChart(10 ** e)!);
    if (10 ** e >= high) break;
  }
  return { constant, toChart, fromChart, ticks, top: ticks.at(-1)! };
}

/** Rows for the chart with each series key on the log scale; the input rows are untouched. */
export function logRows<T extends object>(
  rows: T[],
  keys: string[],
  scale: LogScale,
): T[] {
  return rows.map((row) => {
    const next = { ...row } as Record<string, unknown>;
    for (const key of keys)
      if (key in next) next[key] = scale.toChart(next[key]);
    return next as T;
  });
}

/** An axis label: "0", "0.01", "1", "1,000". */
export const logTickText = (value: number) =>
  value.toLocaleString('en-US', {
    maximumFractionDigits: value < 1 ? -SMALLEST : 0,
  });

/** A tooltip reading at the chart's own precision, except that a reading too small for it shows
 * two significant digits rather than "0": on a log axis a quiet line visibly sits above zero. */
export function logValueText(value: number, precision: number): string {
  if (!Number.isFinite(value)) return '—';
  return value !== 0 && Math.abs(value) < 10 ** -precision
    ? value.toLocaleString('en-US', { maximumSignificantDigits: 2 })
    : value.toLocaleString('en-US', { maximumFractionDigits: precision });
}
