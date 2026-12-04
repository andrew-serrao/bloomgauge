'use client';
import { useEffect, useState } from 'react';
import { readHourlyLoads, type HourlyLoads } from '@/lib/usual-range';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';

const REFRESH_MS = 10 * 60_000;
const RETRY_MS = 60_000;
/** A new install has no file for its first minutes (status "waiting"): ask again each minute
 * this many times, then every REFRESH_MS like any other empty answer. */
const WAITING_RETRIES = 10;
const SHARE_MS = 5 * 60_000;
const TIMEOUT_MS = 20_000;

/** The network view's hourly Load per model (GET /api/network/view, lib/usual-range.ts), for the
 * Model demand card's usual range and the usual a Mac with under a week of its own history
 * is read against (lib/model-load.ts). The series changes once an hour, so it is read every 10
 * minutes; `enabled` false reads nothing. It is a hint on a card that stands without it: a
 * failed read keeps the last good one, tries again in a minute and never raises a connection
 * notice. */
export function useHourlyLoads(
  paused: boolean,
  enabled = true,
): HourlyLoads | null {
  const [loads, setLoads] = useState<HourlyLoads | null>(null);
  const have = loads != null;
  const active = useScreenActive();
  const visible = usePageVisible();
  // Paused (the card is off screen): the first read still happens, then none until it shows again.
  useEffect(() => {
    if (!enabled || !active || !visible || (paused && have)) return;
    let stopped = false;
    let waiting = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const controller = new AbortController();
    const poll = async () => {
      let delay = REFRESH_MS;
      try {
        const value = await sharedGet(
          '/api/network/view',
          SHARE_MS,
          controller.signal,
          (response) => {
            if (!response.ok) throw new Error('Network view unavailable');
            return response.json();
          },
          TIMEOUT_MS,
        );
        const next = readHourlyLoads(value);
        if (!stopped && next) setLoads(next);
        else if (!next) {
          // No series yet ("waiting": a new install's first file is still on its way). The
          // empty answer is not served again from the shared copy, and the next look is soon.
          forgetShared('/api/network/view');
          if (!have && ++waiting <= WAITING_RETRIES) delay = RETRY_MS;
        }
      } catch {
        delay = RETRY_MS;
      }
      if (!stopped && !paused) timer = setTimeout(poll, delay);
    };
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [enabled, active, visible, paused, have]);
  return loads;
}
