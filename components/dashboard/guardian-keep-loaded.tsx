'use client';
import { INTERRUPTED } from '@/lib/guardian-keep-earning';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import {
  dismissRequest,
  keepLoadedBusy,
  keepLoadedRequest,
  readKeepLoaded,
  type KeepLoadedRequest,
  type KeepLoadedView,
} from '@/lib/guardian-keep-loaded';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { SwitchRow } from './std-rows';
import { InfoTip } from './info-tip';
import { countFeature } from '@/lib/feature-counts';

const CONTROL = '/api/optimizer/control';

/** The row's one short line (pass 2); the whole reason (view.reason) is behind its ⓘ. */
const LINE = 'Keeps the model in memory while idle.';

/** Asked before turning on: the setting applies only after Darkbloom restarts once. */
const TURN_ON_TEXT =
  'Darkbloom applies it after one restart. BloomGauge makes that restart the next time the model sits unloaded, so no work is interrupted.';

/** Control → Now → Settings: "Keep my model loaded" (Guardian, native/guardian_idle.py), on by
 * default only for a brand-new install and recommended once for a Mac whose model Darkbloom
 * keeps unloading. Hidden when the Mac's BloomGauge has no such setting. Turning it on asks
 * first, under the row, since it restarts Darkbloom once; the recommendation asks the same way
 * by itself. Turning it off sends at once. */
export function KeepModelLoaded() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<KeepLoadedView | null>(null);
  const [sending, setSending] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');
  const busy = keepLoadedBusy(view);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: busy ? 3000 : 15000,
      load: (signal) => sharedGet(CONTROL, 2500, signal),
      onValue: (value) => setView(readKeepLoaded(value)),
      onError: () => {}, // the optimizer controls report a lost connection
    });
  }, [active, visible, busy]);

  async function send(request: KeepLoadedRequest) {
    if (sending) return;
    setConfirming(false);
    setSending(true);
    setError('');
    try {
      const response = await fetch(CONTROL, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify(request),
      });
      const value: unknown = await response.json().catch(() => null);
      if (!response.ok)
        throw new Error(
          value &&
            typeof value === 'object' &&
            'error' in value &&
            typeof value.error === 'string'
            ? value.error
            : 'Could not save this. Try again.',
        );
      forgetShared(CONTROL);
      if ('enabled' in request)
        countFeature(
          request.enabled ? 'action.keep_loaded_on' : 'action.keep_loaded_off',
        );
      const next = readKeepLoaded(value);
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
  const locked = sending || !view.canChange;
  const offer = view.recommended && !!view.recommendation && !view.enabled;
  const asking = !view.enabled && (confirming || offer);
  return (
    // id: "Why not earning?" scrolls here (lib/guardian-why.ts TARGETS).
    <SwitchRow
      id="guardian-keep-loaded"
      label="Keep my model loaded"
      line={
        <>
          {LINE}{' '}
          <InfoTip label="More about Keep my model loaded">
            {view.reason}
          </InfoTip>
        </>
      }
      checked={view.enabled}
      disabled={locked}
      onChange={(on) =>
        on
          ? setConfirming(true)
          : void send(keepLoadedRequest(false, crypto.randomUUID()))
      }
    >
      {asking && (
        <div className="notice" aria-live="polite">
          {offer && (
            <p>
              <strong>Recommended for this Mac.</strong> {view.recommendation}
            </p>
          )}
          <p>{TURN_ON_TEXT}</p>
          <div className="provider-actions">
            <Button
              variant="outline"
              disabled={locked}
              onClick={() => send(keepLoadedRequest(true, crypto.randomUUID()))}
            >
              {sending ? 'Saving…' : 'Turn on'}
            </Button>
            {confirming ? (
              <Button
                variant="ghost"
                disabled={sending}
                onClick={() => setConfirming(false)}
              >
                Cancel
              </Button>
            ) : (
              <Button
                variant="ghost"
                disabled={sending}
                onClick={() => send(dismissRequest(crypto.randomUUID()))}
              >
                Not now
              </Button>
            )}
          </div>
        </div>
      )}
      {/* No status line that only restates the switch (pass 2): "On. Darkbloom keeps the
          model loaded…" while on, Off while off; the rest (applying, restarting, an error, the
          earlier setting restored) still shows. */}
      {!(
        view.state === 'on' ||
        (view.state === 'off' && /^Off\b/.test(view.detail))
      ) && <p role="status">{view.detail}</p>}
      {error && (
        <p className="notice" role="status">
          {error}
        </p>
      )}
    </SwitchRow>
  );
}
