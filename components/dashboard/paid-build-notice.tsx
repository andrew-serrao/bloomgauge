'use client';
// A $0 build in the Manager list whose paid build is missing (lib/paid-builds.ts): on Control
// under "Models the Manager uses" and on the home's What pays now. Display only.
import { useEffect, useState } from 'react';
import {
  paidBuildText,
  readManagerList,
  type ManagerList,
  type PaidBuild,
} from '@/lib/paid-builds';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { shortModel } from './shared';

export function PaidBuildNotice({
  swaps,
  action,
}: {
  swaps: readonly PaidBuild[];
  /** A button after the words (the home's "Edit the list"), or nothing on Control. */
  action?: { label: string; onClick: () => void } | null;
}) {
  if (!swaps.length) return null;
  return (
    <>
      {swaps.map((swap) => {
        const { title, text } = paidBuildText(swap, shortModel);
        return (
          <div
            key={swap.model}
            className="notice paid-build-notice"
            role="status"
          >
            <strong>{title}</strong>
            <span>{text}</span>
            {action && (
              <button
                type="button"
                className="text-link"
                onClick={action.onClick}
              >
                {action.label}
              </button>
            )}
          </div>
        );
      })}
    </>
  );
}

/** The Manager list facts (on, saved list, paidBuilds) from the light /api/optimizer?view=run,
 * every 2 minutes while shown; null until read or on a failed read. */
export function useManagerList(
  enabled: boolean,
  paused: boolean,
): ManagerList | null {
  const [list, setList] = useState<ManagerList | null>(null);
  const visible = usePageVisible();
  useEffect(() => {
    if (!enabled || !visible) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      const end = Math.floor(Date.now() / 60) * 60;
      try {
        const value = await sharedGet(
          `/api/optimizer?from=${end - 3600}&to=${end}&view=run`,
          60000,
          control.signal,
        );
        setList(readManagerList(value));
      } catch {
        if (!control.signal.aborted) setList(null);
      } finally {
        if (!paused && !control.signal.aborted)
          timer = setTimeout(read, 120000);
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [enabled, paused, visible]);
  return list;
}
