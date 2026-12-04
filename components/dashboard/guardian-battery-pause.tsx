'use client';
import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import {
  BATTERY_LINE,
  PAUSE_CHOICES,
  batteryPauseBusy,
  batteryPauseExplain,
  batteryPauseNote,
  batteryPauseStatus,
  batterySwitchRequest,
  pauseNowRequest,
  readBatteryPause,
  resumeNowRequest,
  type BatteryPauseRequest,
  type BatteryPauseView,
} from '@/lib/guardian-battery-pause';
import { INTERRUPTED } from '@/lib/guardian-keep-earning';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';
import { SwitchRow } from './std-rows';

const CONTROL = '/api/optimizer/control';

/** Control → Now → Settings: "Pause on battery" (Guardian, native/guardian_pause.py), off until
 * you turn it on. Darkbloom then pauses while the Mac runs on battery and serves again on
 * power; Pause now and Resume now do the same by hand, and "Keep serving this time" skips the
 * pause for this stretch of battery. Hidden when the Mac's BloomGauge has no such setting. */
export function PauseOnBattery() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<BatteryPauseView | null>(null);
  const [sending, setSending] = useState(false);
  const [minutes, setMinutes] = useState<number | null>(null);
  const [error, setError] = useState('');
  const busy = batteryPauseBusy(view);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: busy ? 3000 : 10000,
      load: (signal) => sharedGet(CONTROL, 2500, signal),
      onValue: (value) => setView(readBatteryPause(value)),
      onError: () => {}, // the optimizer controls report a lost connection
    });
  }, [active, visible, busy]);

  async function send(request: BatteryPauseRequest) {
    if (sending) return;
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
            : 'Could not do this. Try again.',
        );
      forgetShared(CONTROL);
      const next = readBatteryPause(value);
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
  const status = batteryPauseStatus(view);
  const note = batteryPauseNote(view);
  const actions = view.canPause || view.canResume || view.canKeepServing;
  return (
    <SwitchRow
      id="guardian-battery-pause"
      label="Pause on battery"
      line={
        <>
          {BATTERY_LINE}{' '}
          <InfoTip label="More about Pause on battery">
            {batteryPauseExplain(view)}
          </InfoTip>
        </>
      }
      checked={view.enabled}
      disabled={sending}
      onChange={(on) =>
        void send(batterySwitchRequest(on, crypto.randomUUID()))
      }
    >
      {status && <p role="status">{status}</p>}
      {note && <p>{note}</p>}
      {actions && (
        <div className="provider-actions">
          {view.canPause && (
            <>
              <label className="tune-input">
                <span>Pause for</span>
                <select
                  aria-label="How long to pause"
                  value={minutes ?? ''}
                  disabled={sending}
                  onChange={(e) =>
                    setMinutes(e.target.value ? Number(e.target.value) : null)
                  }
                >
                  {PAUSE_CHOICES.map((choice) => (
                    <option key={choice.label} value={choice.minutes ?? ''}>
                      {choice.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                variant="outline"
                disabled={sending}
                onClick={() =>
                  void send(pauseNowRequest(minutes, crypto.randomUUID()))
                }
              >
                Pause now
              </Button>
            </>
          )}
          {view.canResume && (
            <Button
              variant="outline"
              disabled={sending}
              onClick={() => void send(resumeNowRequest(crypto.randomUUID()))}
            >
              Resume now
            </Button>
          )}
          {view.canKeepServing && (
            <Button
              variant="outline"
              disabled={sending}
              onClick={() => void send(resumeNowRequest(crypto.randomUUID()))}
            >
              Keep serving this time
            </Button>
          )}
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
