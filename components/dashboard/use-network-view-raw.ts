'use client';
import { useEffect, useState } from 'react';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';

const REFRESH_MS = 10 * 60_000;
const RETRY_MS = 60_000;
const SHARE_MS = 5 * 60_000;
const TIMEOUT_MS = 20_000;

/** The network view response as it came (GET /api/network/view), for a card that reads one thing
 * from it (the day-one card, lib/day-one.ts). It shares the one request the other cards make
 * (sharedGet); the hourly series changes once an hour, so it is read every 10 minutes. A failed
 * read keeps the last good one and tries again in a minute; it never raises a connection notice,
 * as the card stands without it. `enabled` false reads nothing. */
export function useNetworkViewRaw(enabled: boolean): unknown {
  const [value, setValue] = useState<unknown>(null);
  const active = useScreenActive();
  const visible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !visible) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const controller = new AbortController();
    const poll = async () => {
      let delay = REFRESH_MS;
      try {
        const next = await sharedGet(
          '/api/network/view',
          SHARE_MS,
          controller.signal,
          (response) => {
            if (!response.ok) throw new Error('Network view unavailable');
            return response.json();
          },
          TIMEOUT_MS,
        );
        if (!stopped) setValue(next);
      } catch {
        delay = RETRY_MS;
      }
      if (!stopped) timer = setTimeout(poll, delay);
    };
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller.abort();
    };
  }, [enabled, active, visible]);
  return value;
}
