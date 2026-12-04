'use client';
// The expected pay per model (lib/expected-pay) for the models a screen shows: one read of
// GET /api/model-insights once a minute while the screen shows, shared between screens that ask
// for the same models (lib/shared-get).
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { expectedByModel, type Expected } from '@/lib/expected-pay';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';

/** model id -> its expected pay (a model with none is absent), or null until the first answer and
 * again when a read fails: a stale figure is never kept on screen, and a screen can tell "not
 * heard yet" from "nothing to stand on". */
export function useExpectedPay(
  ids: readonly string[],
): ReadonlyMap<string, Expected> | null {
  return useExpectedPayRead(ids).expected;
}

/** Failed reads in a row before a screen says so: the retries on "already refreshing" come 5,
 * 10 and 20 s apart, so a busy Mac reads "Loading…", one that cannot answer reads why. */
const FAILURES_SHOWN = 3;

/** The expected pay and, after FAILURES_SHOWN failed reads in a row, why it cannot be read (else
 * ""). Kept while the screen changes, so a screen shown again keeps its figures until the next
 * read; both belong to one model set, so a figure read for other models is never shown. */
export function useExpectedPayRead(ids: readonly string[]): {
  expected: ReadonlyMap<string, Expected> | null;
  error: string;
} {
  const visible = usePageVisible(),
    active = useScreenActive();
  const key = JSON.stringify([...new Set(ids)].sort().slice(0, 32));
  const [read, setRead] = useState<{
    key: string;
    expected: ReadonlyMap<string, Expected> | null;
    error: string;
  }>({ key, expected: null, error: '' });
  useEffect(() => {
    const models: string[] = JSON.parse(key);
    if (!active || !visible || !models.length) return;
    let failures = 0;
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const params = new URLSearchParams({ timezone });
    for (const id of models) params.append('model', id);
    const stop = startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      // The Mac computes two different model lists at a time and answers a third "already
      // refreshing" (native/model_insights.py): try again soon, not a minute later on "–".
      retryMs: 5000,
      timeoutMs: 20000,
      load: async (signal) => {
        const report = (await sharedGet(
          `/api/model-insights?${params}`,
          30000,
          signal,
          async (r) => {
            if (!r.ok) throw new Error('Expected pay unavailable.');
            return r.json();
          },
        )) as { models?: unknown } | null;
        // An answer without its models is a failure, not "nothing to stand on".
        if (!Array.isArray(report?.models))
          throw new Error('Expected pay came back incomplete.');
        return expectedByModel(report);
      },
      onValue: (value) => {
        failures = 0;
        setRead({ key, expected: value, error: '' });
      },
      onError: (e) => {
        setRead({
          key,
          expected: null,
          error: ++failures >= FAILURES_SHOWN ? e.message : '',
        });
      },
    });
    return stop;
  }, [key, active, visible]);
  return read.key === key ? read : { expected: null, error: '' };
}
