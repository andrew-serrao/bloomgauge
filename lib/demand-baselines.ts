import type { BaselineReport } from './optimizer-response';

/** What Demand & earnings needs before its chart means much (Slack, Oct 1). */
export const demandHistoryNote =
  'Not enough history yet. This chart pairs Darkbloom’s demand, which BloomGauge records every minute, with what this Mac earned at the time. It fills in as your Mac earns, usually within a day or two.';

/**
 * A new install's Demand & earnings, which a tester took for missing data: too little paired
 * history to compare yet (the collector's repeatable(): 2 warm hours in 4+ periods on 2+
 * dates), and not because a short or past range was chosen. The note then stands in for
 * the chart; it goes once the history is enough.
 */
export function demandHistoryLearning(
  report: Pick<BaselineReport, 'from' | 'to' | 'periods' | 'repeatable'>,
  live: boolean,
): boolean {
  if (report.repeatable !== false || !live) return false;
  const first = report.periods.reduce(
    (min, p) => Math.min(min, p.at),
    Infinity,
  );
  // Paired history that starts well after the range does is young; one that fills the
  // range is short only because the range is.
  return (
    first === Infinity ||
    first - report.from > Math.min(86400, (report.to - report.from) / 4)
  );
}
