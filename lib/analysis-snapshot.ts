/**
 * Which range the Manager snapshot (GET /api/optimizer?from&to) covers: the tab polls it. On
 * Analysis (1.62) every view reads the picked range from it (Best model's You column, One model's
 * time-of-day grid), so it is that range; every other screen takes only the
 * Manager's decision and its last day, a cheap read. Hopping between Analysis views keeps one key,
 * so it neither refetches nor blanks.
 *
 * No React, so it runs under `node --test`.
 */

/** The key of the last-day range ({ preset: '24h' } as the tab saves a range). */
export const DAY_KEY = JSON.stringify({ preset: '24h' });

export function snapshotKey({
  analysis,
  rangeKey,
}: {
  /** Analysis is the screen showing; every other screen reads the last day. */
  analysis: boolean;
  /** The range picked, as the tab keeps it (JSON). */
  rangeKey: string;
}): string {
  return analysis ? rangeKey : DAY_KEY;
}
