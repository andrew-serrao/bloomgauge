'use client';
// One read of the network counts (lib/network-counts.ts) shared by every place that shows them:
// the Privacy line, Overview, each estimate tag and the menu bar panel. GET /api/activity-sharing
// carries them; read at most every 10 minutes while something on screen wants them.
import { useEffect, useState } from 'react';
import { requestActivitySharing } from '@/lib/activity-sharing';
import type { NetworkCounts } from '@/lib/network-counts';

const EVERY_MS = 600_000;
let value: NetworkCounts | null = null;
let readAt = 0;
let pending: Promise<void> | null = null;
const listeners = new Set<(v: NetworkCounts | null) => void>();

function read() {
  if (pending || Date.now() - readAt < EVERY_MS) return;
  pending = requestActivitySharing().then(({ status }) => {
    pending = null;
    if (!status) return;
    readAt = Date.now();
    value = status.network;
    listeners.forEach((l) => l(value));
  });
}

/** Seed from a status the caller already read (the Privacy switch), so both agree at once. */
export function noteNetworkCounts(next: NetworkCounts | null) {
  value = next;
  readAt = Date.now();
  listeners.forEach((l) => l(value));
}

export function useNetworkCounts(): NetworkCounts | null {
  const [now, setNow] = useState(value);
  useEffect(() => {
    listeners.add(setNow);
    read();
    const timer = window.setInterval(read, EVERY_MS);
    return () => {
      listeners.delete(setNow);
      window.clearInterval(timer);
    };
  }, []);
  return now;
}
