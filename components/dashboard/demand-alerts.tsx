'use client';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { rate } from '@/lib/optimizer-manager';
import { useScreenActive } from './app-navigation';
import { age, num, shortModel } from './shared';
import { timesUsual } from '@/lib/glossary';
import { InfoTip } from './info-tip';
import { ActionRow, FoldRow, SwitchRow } from './std-rows';

type DemandModel = {
  model: string;
  status: string;
  detail: string;
  current: boolean;
  observedAt?: number;
  load: number | null;
  baselineLoad: number | null;
  loadRatio: number | null;
  pressureRatio: number | null;
  localRatePerHour: number | null;
  localWarmHours: number;
  baselineScope?: string;
  baselineHours?: number;
  baselineDays?: number;
};
type DemandState = {
  at: number;
  status: string;
  models: DemandModel[];
  alerts: { id: string; model: string; at: number }[];
};
type PushDevice = {
  id: string;
  status: string;
  lastAttemptAt?: number | null;
  lastSentAt?: number | null;
  lastError?: string | null;
  lastTestAt?: number | null;
  lastTestResultAt?: number | null;
  lastTestError?: string | null;
  retryAfter?: number | null;
};
type PushState = {
  supported: boolean;
  contactConfigured?: boolean;
  publicKey?: string;
  subscriptionCount: number;
  subscriptionId?: string;
  subscriptions?: PushDevice[];
  lastSentAt?: number | null;
  lastError?: string | null;
  detail?: string;
};
async function readJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Waiting for the connection…');
  return response.json();
}
async function savePush(body: object): Promise<PushState> {
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch('/api/demand-alerts/notifications', {
      method: 'POST',
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': 'demand-alerts',
      },
      body: JSON.stringify(body),
    });
    const data = (await response.json()) as PushState & { error?: string };
    if (!response.ok)
      throw new Error(data.error || 'Could not save notifications.');
    return data;
  } finally {
    clearTimeout(deadline);
  }
}
function applicationKey(encoded: string) {
  const value = atob(encoded.replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(value, (char) => char.charCodeAt(0));
}
async function bounded<T>(operation: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      operation,
      new Promise<never>((_, reject) => {
        timer = setTimeout(
          () =>
            reject(
              new Error(
                'Timed out. Check this device’s permission, then retry.',
              ),
            ),
          20000,
        );
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

/** This device's phone push subscription: a switch row, then the "Send a test" fold with the
 * Mac's test (`macTest`) and this device's (pass 2, More › Settings › Notifications). Inside
 * StdRows. `legacy`: the old model-switch row, when the Mac runs a BloomGauge without
 * notification settings (no Mac test, so the test is a plain row). */
export function PhoneNotifications({
  legacy = false,
  macTest,
}: {
  legacy?: boolean;
  macTest?: ReactNode;
}) {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [data, setData] = useState<PushState | null>(null);
  const [registered, setRegistered] = useState(false);
  const [deviceId, setDeviceId] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [initializing, setInitializing] = useState(true);
  const [error, setError] = useState('');
  const [readError, setReadError] = useState('');
  const [testAt, setTestAt] = useState<number>();
  const writing = useRef(false);
  const supported =
    typeof window !== 'undefined' &&
    window.isSecureContext &&
    'Notification' in window &&
    'PushManager' in window &&
    'serviceWorker' in navigator;
  const device = data?.subscriptions?.find((s) => s.id === deviceId);
  const expired = device?.status === 'expired';
  const enabled = registered && !!device && !expired;
  const contactMissing = data?.contactConfigured === false;
  const coolingDown =
    Math.max(device?.retryAfter ?? 0, (device?.lastTestAt ?? 0) + 60) >
    Date.now() / 1000;
  const testComplete =
    testAt != null && (device?.lastTestResultAt ?? 0) >= testAt;
  useEffect(() => {
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 15000);
    let disposed = false;
    void (async () => {
      try {
        const state = await readJson<PushState>(
          '/api/demand-alerts/notifications',
          controller.signal,
        );
        if (disposed) return;
        setData(state);
        if (!supported || !state.supported) return;
        const registration = await bounded(
          navigator.serviceWorker.getRegistration('/'),
        );
        if (registration) await bounded(registration.update());
        const subscription = registration
          ? await bounded(registration.pushManager.getSubscription())
          : null;
        if (disposed) return;
        if (subscription && Notification.permission === 'granted') {
          const renewed = await savePush({
            action: 'subscribe',
            subscription: subscription.toJSON(),
          });
          if (!disposed) {
            setData(renewed);
            setDeviceId(renewed.subscriptionId);
            setRegistered(true);
          }
        }
      } catch (e) {
        if (!disposed)
          setError(
            e instanceof Error
              ? e.message
              : 'Could not load notification settings.',
          );
      } finally {
        clearTimeout(deadline);
        if (!disposed) setInitializing(false);
      }
    })();
    return () => {
      disposed = true;
      clearTimeout(deadline);
      controller.abort();
    };
  }, [supported]);

  useEffect(() => {
    if (!active || !visible || initializing || busy) return;
    return startChartPolling<PushState>({
      load: (signal) => readJson('/api/demand-alerts/notifications', signal),
      intervalMs: 5000,
      onValue: (state) => {
        if (writing.current) return;
        setData(state);
        setReadError('');
        if (supported && Notification.permission !== 'granted')
          setRegistered(false);
      },
      onError: (e) => {
        if (!writing.current) setReadError(e.message);
      },
    });
  }, [active, visible, initializing, busy, supported]);

  async function change() {
    if (writing.current) return;
    writing.current = true;
    setBusy(true);
    setError('');
    setTestAt(undefined);
    try {
      if (enabled) {
        const registration = await bounded(
          navigator.serviceWorker.getRegistration('/'),
        );
        const subscription = registration
          ? await bounded(registration.pushManager.getSubscription())
          : null;
        if (subscription) {
          setData(
            await savePush({
              action: 'unsubscribe',
              endpoint: subscription.endpoint,
            }),
          );
          await bounded(subscription.unsubscribe());
        }
        setRegistered(false);
        setDeviceId(undefined);
      } else {
        // Ask inside the explicit button gesture, as required by phone browsers.
        const permission = await Notification.requestPermission();
        if (permission !== 'granted')
          throw new Error(
            'Notifications are blocked. Allow them in your phone’s settings.',
          );
        if (!data?.publicKey)
          throw new Error('Not connected yet. Try again.');
        await bounded(
          navigator.serviceWorker.register('/push-sw.js', { scope: '/' }),
        );
        const registration = await bounded(navigator.serviceWorker.ready);
        let existing = await bounded(
          registration.pushManager.getSubscription(),
        );
        if (expired && existing) {
          await bounded(existing.unsubscribe());
          existing = null;
        }
        const subscription =
          existing ??
          (await bounded(
            registration.pushManager.subscribe({
              userVisibleOnly: true,
              applicationServerKey: applicationKey(data.publicKey),
            }),
          ));
        const saved = await savePush({
          action: 'subscribe',
          subscription: subscription.toJSON(),
        });
        setData(saved);
        setDeviceId(saved.subscriptionId);
        setRegistered(true);
      }
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : 'Could not enable notifications. Try again.',
      );
    } finally {
      writing.current = false;
      setBusy(false);
    }
  }
  async function sendTest() {
    if (writing.current || !deviceId) return;
    writing.current = true;
    setBusy(true);
    setError('');
    try {
      const saved = await savePush({
        action: 'test',
        subscriptionId: deviceId,
      });
      setData(saved);
      setTestAt(
        saved.subscriptions?.find((s) => s.id === deviceId)?.lastTestAt ??
          undefined,
      );
    } catch (e) {
      setError(
        e instanceof Error ? e.message : 'Could not send a test notification.',
      );
    } finally {
      writing.current = false;
      setBusy(false);
    }
  }
  const status = !supported
    ? 'Not supported in this browser'
    : initializing
      ? 'Connecting…'
      : busy
        ? 'Saving…'
        : enabled
          ? legacy
            ? 'On for this device'
            : 'On · gets the Phone alerts above'
          : 'On iPhone: Safari → Add to Home Screen, then turn on there';
  const notices = (
    <>
      {data && (!data.supported || contactMissing) && (
        <p className="notice">{data.detail}</p>
      )}
      {device?.lastError && <p className="notice">{device.lastError}</p>}
      {readError && <p className="notice">Not live · {readError}</p>}
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
    </>
  );
  const testLine =
    testAt != null
      ? testComplete
        ? device?.lastTestError
          ? `Test failed: ${device.lastTestError}`
          : 'Test sent · check this device'
        : 'Test queued · keep BloomGauge open on the Mac'
      : coolingDown
        ? 'Test again later'
        : device?.lastSentAt
          ? `Last sent ${age(device.lastSentAt)}`
          : 'No delivery yet';
  const phoneTest = enabled && (
    <ActionRow
      label="This phone or browser"
      line={<span role="status">{testLine}</span>}
      action="Send a test"
      actionLabel="Send a test to this phone or browser"
      disabled={initializing || contactMissing || coolingDown || !!readError}
      busy={busy}
      onAction={() => void sendTest()}
    />
  );
  return (
    <>
      <SwitchRow
        label={
          legacy ? (
            'Model-switch notifications'
          ) : (
            <>
              This phone or browser
              {/* The privacy note and the night tip, one tap away (Andrew, Oct 8: fewer
                  words). */}
              <InfoTip label="About phone notifications">
                Phone notifications are encrypted on their way through Apple’s
                or Google’s push service. With Show amounts off, alerts say
                “well above usual” instead.
              </InfoTip>
            </>
          )
        }
        line={status}
        checked={enabled}
        disabled={!supported || !data?.supported || busy || initializing}
        onChange={() => void change()}
      >
        {notices}
      </SwitchRow>
      {legacy ? (
        phoneTest
      ) : (
        <FoldRow
          className="notification-tests"
          label="Send a test"
          line={enabled ? 'To this Mac or this phone' : 'To this Mac'}
        >
          {macTest}
          {phoneTest}
        </FoldRow>
      )}
    </>
  );
}

/** Demand watch (pass 2: a fold in More › Settings › Notifications, beside the Demand spikes
 * alert it feeds; it was a card on Analysis › Network). What it watches, each model's reading
 * and its recent spikes. Mount it only while its fold is open: it reads every 15 s. */
export function DemandWatch() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [data, setData] = useState<DemandState | null>(null);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling<DemandState>({
      load: (signal) => readJson('/api/demand-alerts', signal),
      intervalMs: 15000,
      onValue: (value) => {
        setData(value);
        setError('');
      },
      onError: (e) => setError(e.message),
    });
  }, [active, visible]);
  const stale =
    !!error ||
    !data ||
    Date.now() / 1000 - data.at > 120 ||
    data.status === 'stale';
  const models = data?.models ?? [];
  const labels: Record<string, string> = {
    spike: 'Sustained spike',
    watching: 'Checking spike',
    normal: 'No spike',
    learning: 'Learning usual demand',
    stale: 'Waiting for data',
    no_headroom: 'No free capacity',
  };
  return (
    <div className="demand-watch">
      <p className="small muted">
        Checks each model every minute for a sustained rise in requests and Load
        (requests per Mac serving it).
      </p>
      {stale && (
        <p className="notice">
          {error ||
            'Waiting for a fresh scan. Saved readings are not live alerts.'}
        </p>
      )}
      {!models.length && !stale && (
        <p className="small muted">
          Waiting for eligible models and enough recorded network history.
        </p>
      )}
      {!!models.length && (
        <ol className="manager-evidence-rows demand-watch-rows">
          {(expanded ? models : models.slice(0, 4)).map((model) => (
            <li
              key={model.model}
              className={
                !stale && model.status === 'spike' ? 'is-spike' : undefined
              }
            >
              <div className="manager-evidence-model">
                <strong>
                  {shortModel(model.model)}
                  {model.current ? ' · Serving' : ''}
                </strong>
              </div>
              <div className="manager-evidence-rate">
                <small>
                  {stale ? 'Saved' : (labels[model.status] ?? model.status)}
                </small>
              </div>
              <small className="manager-evidence-why">
                {[
                  `${num(model.load, 1)} requests (${
                    model.loadRatio != null
                      ? timesUsual(model.loadRatio)
                      : 'learning usual'
                  })`,
                  `Load ${
                    model.pressureRatio != null
                      ? timesUsual(model.pressureRatio)
                      : '—'
                  }`,
                  model.localRatePerHour != null
                    ? `${rate(model.localRatePerHour)} here over ${num(model.localWarmHours, 1)} h serving`
                    : '',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </small>
              {model.status !== 'normal' && (
                <small className="manager-evidence-why">{model.detail}</small>
              )}
            </li>
          ))}
        </ol>
      )}
      {models.length > 4 && (
        <button
          type="button"
          className="text-link"
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? 'Show fewer models' : `Show all ${models.length} models`}
        </button>
      )}
      <p className="footnote">
        Requests are a demand signal, not completed work. ¢/h is this Mac’s
        verified pay for that model, idle time serving included.
      </p>
      {!!data?.alerts.length && (
        <>
          <p className="small">
            <strong>Recent spikes</strong>
          </p>
          {data.alerts.slice(0, 10).map((event) => (
            <p className="small muted" key={event.id}>
              {shortModel(event.model)} ·{' '}
              {new Date(event.at * 1000).toLocaleString([], {
                weekday: 'short',
                hour: 'numeric',
                minute: '2-digit',
              })}
            </p>
          ))}
        </>
      )}
    </div>
  );
}
