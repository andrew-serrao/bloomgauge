'use client';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import { InfoTip } from './info-tip';
import { SwitchRow } from './std-rows';
import {
  INTERRUPTED,
  TURN_OFF_QUESTION,
  dayWord,
  keepEarningExplain,
  keepEarningLine,
  keepEarningRequest,
  keepEarningStatus,
  lastDetail,
  readKeepEarning,
  type KeepEarningView,
} from '@/lib/guardian-keep-earning';
import { SLOTS_TITLE, rotationText } from '@/lib/model-slots';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { countFeature } from '@/lib/feature-counts';

const CONTROL = '/api/optimizer/control';

const time = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });

/** Control → Now → Settings: "Keep this Mac earning" (Guardian, native/guardian_modes.py), on
 * by default. With the Manager off, BloomGauge still reloads or restarts the model you chose
 * when Darkbloom stops serving it. Hidden when the Mac's BloomGauge has no such setting. Only
 * the switch and its title toggle it, and turning it off asks first: a tap on the status (to
 * read it on the phone) must not stop recovery. */
export function KeepEarning() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const navigation = useAppNavigation();
  const [view, setView] = useState<KeepEarningView | null>(null);
  const [sending, setSending] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 15000,
      load: (signal) => sharedGet(CONTROL, 2500, signal),
      onValue: (value) => setView(readKeepEarning(value)),
      onError: () => {}, // the optimizer controls report a lost connection
    });
  }, [active, visible]);

  async function send(enabled: boolean) {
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
        body: JSON.stringify(keepEarningRequest(enabled, crypto.randomUUID())),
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
      countFeature(
        enabled ? 'action.keep_earning_on' : 'action.keep_earning_off',
      );
      const next = readKeepEarning(value);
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
  const day = view.last ? dayWord(view.last.at, view.at) : '';
  const status = keepEarningStatus(view);
  const note = view.attention
    ? view.attention
    : view.last
      ? `${day ? `${day} ` : ''}${time(view.last.at)} · ${lastDetail(view)}`
      : null;
  return (
    // id: "Why not earning?" scrolls here (lib/guardian-why.ts TARGETS).
    <SwitchRow
      id="guardian-keep-earning"
      label={view.label}
      line={
        <>
          {keepEarningLine(view)}{' '}
          <InfoTip label="More about Keep this Mac earning">
            {keepEarningExplain(view)}
          </InfoTip>
        </>
      }
      checked={view.enabled}
      disabled={sending || !view.canChange}
      onChange={(on) => (on ? void send(true) : setConfirming(true))}
    >
      {status && <p role="status">{status}</p>}
      {note && <p>{note}</p>}
      {view.rotation && (
        // Darkbloom's own list of models taking turns: say so and point to the setting.
        <p>
          {rotationText(view.rotation.slots, view.rotation.selected)}{' '}
          <button
            type="button"
            className="text-link"
            onClick={() => navigation.navigate('now#controls')}
          >
            {SLOTS_TITLE} →
          </button>
        </p>
      )}
      {confirming && view.enabled && (
        <div className="notice" aria-live="polite">
          <p>{TURN_OFF_QUESTION}</p>
          <div className="provider-actions">
            <Button
              variant="outline"
              disabled={sending || !view.canChange}
              onClick={() => void send(false)}
            >
              Turn off
            </Button>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Keep it on
            </Button>
          </div>
        </div>
      )}
      {error && (
        <p className="notice" role="status">
          {error}
        </p>
      )}
    </SwitchRow>
  );
}
