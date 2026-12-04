'use client';
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  EXPLORE_LINE,
  INTERRUPTED,
  exploreExplain,
  exploreRequest,
  readExplore,
  type ExploreView,
} from '@/lib/manager-explore';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';
import { SwitchRow } from './std-rows';

const CONTROL = '/api/optimizer/control';

/** Control → Now → Settings: "Let the Manager try new models" (native/explore.py), on by
 * default. Hidden when the Mac's BloomGauge has no such setting. */
export function ManagerExplore() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<ExploreView | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 10000,
      load: (signal) => sharedGet(CONTROL, 2500, signal),
      onValue: (value) => setView(readExplore(value)),
      onError: () => {}, // the optimizer controls report a lost connection
    });
  }, [active, visible]);

  async function send(on: boolean) {
    if (sending) return;
    setSending(true);
    setError('');
    try {
      const response = await fetch(CONTROL, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: { 'Content-Type': 'application/json', 'X-Bloom-Action': 'optimizer' },
        body: JSON.stringify(exploreRequest(on)),
      });
      const value: unknown = await response.json().catch(() => null);
      if (!response.ok)
        throw new Error(
          value && typeof value === 'object' && 'error' in value && typeof value.error === 'string'
            ? value.error
            : 'Could not change it. Try again.',
        );
      forgetShared(CONTROL);
      const next = readExplore(value);
      if (next) setView(next);
    } catch (e) {
      setError(
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : INTERRUPTED,
      );
    } finally {
      setSending(false);
    }
  }

  if (!view) return null;
  return (
    <SwitchRow
      id="manager-explore"
      label="Let the Manager try new models"
      line={
        <>
          {EXPLORE_LINE}{' '}
          <InfoTip label="More about trying new models">{exploreExplain()}</InfoTip>
        </>
      }
      checked={view.on}
      disabled={sending}
      onChange={(on) => void send(on)}
    >
      {error && <p role="alert">{error}</p>}
    </SwitchRow>
  );
}
