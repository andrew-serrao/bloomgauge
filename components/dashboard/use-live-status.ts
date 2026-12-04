'use client';
// This Mac's live status (lib/live-status.ts) for a screen: its summary (the word My Macs
// gives it, polled once for every screen that asks), the request in flight, and the switch
// readout. `serving` is the snapshot's provider.servingNow, `at` its clock.
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { liveStatus, type LiveStatus } from '@/lib/live-status';
import { sharedGet } from '@/lib/shared-get';
import { useSwitchReadout } from '@/lib/switch-readout-store';
import { thisMacBase, type ThisMacBase } from '@/lib/this-mac-status';
import { switchSide } from '@/lib/working-line';
import { shortModel } from './shared';

const NONE: ThisMacBase = { base: null, reason: null, pause: null };

export function useLiveStatus({
  active,
  serving,
  at,
}: {
  /** The screen shows and the page is visible: only then is anything polled. */
  active: boolean;
  serving: unknown;
  at?: number;
}): LiveStatus {
  const [base, setBase] = useState<ThisMacBase>(NONE);
  useEffect(() => {
    if (!active) return;
    return startChartPolling({
      load: async (signal) =>
        thisMacBase(
          await sharedGet('/api/machines/summary?hours=1', 15000, signal),
        ),
      onValue: setBase,
      onError: () => setBase(NONE),
      intervalMs: 20000,
    });
  }, [active]);
  const reading = useSwitchReadout('strip', active);
  return liveStatus({
    base: base.base,
    reason: base.reason,
    pause: base.pause,
    working: at == null ? null : serving,
    side: switchSide(reading?.readout, shortModel),
    now: at ?? 0,
  });
}
