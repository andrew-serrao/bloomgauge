/**
 * Expected pay by model as ranked ranges: one row a model, best first, each a bar from the low to the
 * high of its band and a dot at its expected pay, all on one cents-an-hour axis. Where a model sits
 * on the page says nothing but its rank; where its bar sits on the axis says what it pays.
 *
 * No React, so it runs under `node --test`.
 */
import { yTicks } from './analysis-compare';
import type { Band } from './expected-pay';

export type RangeRow = { id: string; band: Band | null };

export type RangePlan = {
  /** Axis ticks in cents an hour, from 0. */
  ticks: number[];
  /** The axis's top (the last tick). */
  max: number;
  /** Per model, 0..1 across the axis; null: no band to draw. */
  rows: {
    id: string;
    low: number;
    mid: number;
    high: number;
    rough: boolean;
    /** 0..1 across the axis: the darker middle; null: none. */
    middle: { low: number; high: number } | null;
  }[];
};

const usable = (b: Band | null): b is Band =>
  b !== null &&
  [b.low, b.mid, b.high].every((v) => Number.isFinite(v) && v >= 0) &&
  b.low <= b.mid &&
  b.mid <= b.high;

/** The axis reaches the highest band; a floor of 0.5¢, so a quiet day still fills the width. */
export function rangePlan(rows: readonly RangeRow[]): RangePlan {
  let top = 0.5;
  for (const r of rows) if (usable(r.band)) top = Math.max(top, r.band.high);
  const ticks = yTicks(top);
  const max = ticks[ticks.length - 1];
  return {
    ticks,
    max,
    rows: rows.flatMap((r) =>
      usable(r.band)
        ? [
            {
              id: r.id,
              low: r.band.low / max,
              mid: r.band.mid / max,
              high: r.band.high / max,
              rough: r.band.rough,
              middle:
                r.band.middle && !r.band.rough
                  ? { low: r.band.middle.low / max, high: r.band.middle.high / max }
                  : null,
            },
          ]
        : [],
    ),
  };
}

/** "0", "5¢", "0.5¢": the axis's tick labels. */
export const rangeTickText = (tick: number) =>
  tick === 0 ? '0' : `${Number(tick.toFixed(2))}¢`;
