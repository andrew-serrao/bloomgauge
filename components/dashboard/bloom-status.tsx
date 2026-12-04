'use client';
import { useEffect, useRef, useState } from 'react';
import {
  bloomHealth,
  advanceBloomStatus,
  bloomStatusLabel,
  type BloomHealthSnapshot,
  type BloomStatusState,
} from '@/lib/bloom-status';
import { age } from './shared';
import { Pause, Play, RefreshCw } from 'lucide-react';
import { useAppNavigation } from './app-navigation';
import { useRefreshState } from './pull-to-refresh';
import { requestRefresh } from '@/lib/refresh-signal';
import { headerLight } from '@/lib/switch-readout';
import { useSwitchReadout } from '@/lib/switch-readout-store';
import './switch-readout.css';

export function BloomStatus({
  data,
  now,
  error,
  paused,
  visible,
  onPausedChange,
}: {
  data: BloomHealthSnapshot | null;
  now: number;
  error: string;
  paused: boolean;
  visible: boolean;
  /** Pause or resume the live view: the panel's button (it left the top bar, 1.62 polish). */
  onPausedChange?: (paused: boolean) => void;
}) {
  const [startedAt] = useState(() => Date.now() / 1000),
    [state, setState] = useState<BloomStatusState | null>(null);
  const panel = useRef<HTMLDetailsElement>(null);
  // Phone only: the tap alternative to pull to refresh (the Mac view is unchanged).
  const { mobile } = useAppNavigation();
  const refresh = useRefreshState();
  // 1.61: while the collector sends a fresh switch readout, "is a model ready?" is its
  // answer (Ready, Switching, Checking or Not ready), the same one the card shows.
  const reading = useSwitchReadout('header', !paused && visible);
  const light = reading ? headerLight(reading.readout) : null;
  const health = bloomHealth(
    data,
    now,
    startedAt,
    error,
    paused,
    visible,
    light,
  );
  useEffect(() => {
    setState((previous) => advanceBloomStatus(previous, health, now));
  }, [health.tone, health.urgent, health.immediate, now]);
  useEffect(() => {
    const close = (event: PointerEvent) => {
      if (panel.current && !panel.current.contains(event.target as Node))
        panel.current.open = false;
    };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, []);
  // Hard faults and intentional pauses bypass the presentation grace period.
  const tone =
    health.urgent ||
    health.immediate ||
    health.tone === 'red' ||
    health.tone === 'neutral'
      ? health.tone
      : (state?.tone ?? health.tone);
  const label =
    tone === health.tone && health.label
      ? health.label
      : tone === 'neutral' && !paused
        ? 'Background'
        : bloomStatusLabel[tone];
  const recovering = tone !== health.tone && health.tone === 'green';
  return (
    <details
      ref={panel}
      className={`bloom-status bloom-status-${tone}`}
      data-bloom-status={tone}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.currentTarget.open = false;
          event.currentTarget.querySelector('summary')?.focus();
        }
      }}
    >
      <summary aria-label={`BloomGauge status: ${label}. Show details`}>
        <i aria-hidden="true" />
        <span role="status" aria-live="polite">
          {label}
        </span>
      </summary>
      <div className="bloom-status-details">
        <strong>BloomGauge status · {label}</strong>
        <p>
          {recovering
            ? 'Readings have resumed. Checking that the connection stays steady before returning to green.'
            : health.detail}
        </p>
        <dl>
          <dt>Dashboard reading</dt>
          <dd>{data ? age(data.at) : 'Not received'}</dd>
          <dt>Confirmed earnings</dt>
          <dd>
            {data?.earnings?.updatedAt
              ? age(data.earnings.updatedAt)
              : 'Not received'}
          </dd>
        </dl>
        {mobile && !paused && visible && (
          <button
            type="button"
            className="bloom-status-refresh"
            disabled={refresh.running}
            onClick={() => {
              // Close the panel so the refresh indicator and the cards show.
              if (panel.current) panel.current.open = false;
              panel.current?.querySelector('summary')?.focus();
              void requestRefresh();
            }}
          >
            <RefreshCw size={14} aria-hidden="true" />
            {refresh.running ? 'Refreshing…' : 'Refresh now'}
          </button>
        )}
        {onPausedChange && (
          <button
            type="button"
            className="bloom-status-pause"
            onClick={() => onPausedChange(!paused)}
          >
            {paused ? (
              <Play size={14} aria-hidden="true" />
            ) : (
              <Pause size={14} aria-hidden="true" />
            )}
            {paused ? 'Resume live view' : 'Pause live view'}
          </button>
        )}
        {error && health.detail !== error && !health.detail.includes(error) && (
          <p className="small muted">{error}</p>
        )}
        <p className="small muted">
          Green: current. Yellow: updating or switching models. Red: needs
          attention. Gray: paused.
        </p>
      </div>
    </details>
  );
}
