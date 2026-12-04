// Darkbloom's earnings feed failing on Darkbloom's side (native/collector.py
// earnings_on_darkbloom → /api/snapshot earnings.darkbloomSide): said plainly, and never a
// BloomGauge problem report. Oct 7 03:23 UTC, five Macs auto-sent "connection · earnings"
// within one second for one Darkbloom outage.

export type EarningsFeed = {
  status: string;
  error?: string | null;
  darkbloomSide?: unknown;
};

export const darkbloomEarningsDown =
  'Darkbloom’s earnings feed isn’t answering. Not your Mac, not BloomGauge; it retries on its own.';

/** Earnings out of date for a reason worth a "connection · earnings" problem report:
 *  stale or failing, and not on Darkbloom's side. */
export function earningsReportable(earnings: EarningsFeed): boolean {
  return (
    ['stale', 'error'].includes(earnings.status) &&
    earnings.darkbloomSide !== true
  );
}

/** The setup screen's Confirmed earnings line (native/setup.py earningsConnection): Darkbloom's
 *  side in the same plain words, else the Mac app's own detail. */
export function setupEarningsText(
  connection: { detail?: string; darkbloomSide?: unknown } | undefined,
): string {
  return connection?.darkbloomSide === true
    ? darkbloomEarningsDown
    : (connection?.detail ?? '');
}

/** The words after "Earnings:" in the notice: Darkbloom's side in plain words, else the
 *  Mac app's own error. */
export function earningsNoticeText(earnings: EarningsFeed): string {
  return earnings.darkbloomSide === true
    ? darkbloomEarningsDown
    : (earnings.error ?? '');
}
