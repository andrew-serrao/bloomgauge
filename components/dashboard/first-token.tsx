'use client';
// The first-token row inside the Overview graph card (live-load.tsx): this Mac's number,
// the network's estimate for its model, and the last three hours of both. Without the
// Darkbloom sign-in there is no Mac number and the row shows the network estimate alone.
import { useEffect, useState } from 'react';
import {
  current,
  ms,
  scaleMax,
  segments,
  validFirstToken,
  type FirstTokenData,
} from '@/lib/first-token';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { shortModel } from './shared';

const W = 120;
const H = 30;

export function FirstToken({
  model,
  paused,
}: {
  model: string | null | undefined;
  paused: boolean;
}) {
  const [data, setData] = useState<{
    key: string;
    value: FirstTokenData;
  } | null>(null);
  const active = useScreenActive();
  const visible = usePageVisible();
  const key = model ?? '';
  useEffect(() => {
    if (!active || !visible || paused) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(
          `/api/first-token?model=${encodeURIComponent(key)}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('First token is unavailable.');
        const d: unknown = await res.json();
        if (!validFirstToken(d))
          throw Error('Incomplete first token response.');
        return d;
      },
      onValue: (value) => setData({ key, value }),
      onError: () => {},
      intervalMs: 30000,
      repeat: true,
    });
  }, [key, paused, active, visible]);
  const d = data?.key === key ? data.value : null;
  const now = d?.to ?? 0;
  const mac = d ? current(d.mac, now) : null;
  const net = d ? current(d.net, now) : null;
  const hi = d ? scaleMax(d.mac, d.net) : 50;
  const name = model ? shortModel(model) : null;
  const label =
    mac != null
      ? 'First token'
      : net != null && name
        ? `First token on ${name}, network estimate`
        : 'First token';
  const lead = mac ?? net;
  return (
    <div className="first-token" aria-label="First token time, last 3 hours">
      <div className="first-token-read">
        <span>{label}</span>
        <strong className={mac == null ? 'is-net' : undefined}>
          {lead == null ? '—' : ms(lead)}
        </strong>
        {mac != null && net != null && (
          <em>
            network <b>{ms(net)}</b>
          </em>
        )}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
        {d &&
          segments(d.net, d.from, d.to, hi, W, H).map((points, i) => (
            <polyline
              key={`n${i}`}
              className={mac == null ? 'line-net-solid' : 'line-net'}
              points={points}
            />
          ))}
        {d &&
          segments(d.mac, d.from, d.to, hi, W, H).map((points, i) => (
            <polyline key={`m${i}`} className="line-mac" points={points} />
          ))}
      </svg>
      <small>
        {lead == null
          ? 'Shows while this Mac is serving a model.'
          : mac != null
            ? `Last 3 h · ${name ?? 'this Mac'} · Darkbloom’s smoothed average for this Mac; network is its estimate for the model`
            : 'Last 3 h · sign in to Darkbloom to see this Mac’s own number'}
      </small>
    </div>
  );
}
