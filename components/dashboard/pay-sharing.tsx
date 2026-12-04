'use client';
// Pay summaries (native/pay_sharing.py, lib/pay-sharing.ts), part of "anonymous usage data" in
// the app (Andrew, Oct 3): the Models screen's line about what its starting estimates are built
// from. Their switch is the one "Share anonymous usage data" (feature-counts.tsx).
import { useEffect, useState } from 'react';
import { estimatesLine, requestPaySharing } from '@/lib/pay-sharing';
import { useScreenActive } from './app-navigation';

/** The Models screen's line: how many Macs like this one its starting estimates were built
 * from. Reads only. */
export function StartingEstimates() {
  const active = useScreenActive();
  const [macs, setMacs] = useState<number | null>(null);
  const [days, setDays] = useState(0);
  useEffect(() => {
    if (!active) return;
    let stopped = false;
    void requestPaySharing().then(({ status }) => {
      if (!stopped && status) {
        setMacs(status.macsLikeThis);
        setDays(status.daysLikeThis ?? 0);
      }
    });
    return () => {
      stopped = true;
    };
  }, [active]);
  if (macs === null) return null;
  return <p className="footnote starting-estimates">{estimatesLine(macs, days)}</p>;
}
