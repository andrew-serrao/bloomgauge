'use client';
import { useRef, useState, type CSSProperties } from 'react';
import { num, RangePicker, shortModel, type Range } from './shared';
import { RateTrend } from './rate-trend';
import { FoldRow, StdRows } from './std-rows';
import { LazyFold, Segmented } from './lazy-fold';
import { HourlyOutputChart, type Forecast } from './forecast';
import { pulseDial } from '@/lib/earnings-pulse';
import { tokensPerHourLabel } from '@/lib/hero-traffic';
import {
  trafficRate,
  trafficReading,
  type TrafficPulseData,
} from '@/lib/traffic-pulse';

/** Tokens read as tokens per hour (the glossary's Tokens/hour; the provider counts per
 * second, so readings are ×3600); requests stay per minute. */
const PER_HOUR = 3600;
/** Output by hour reads the last day (redesign pass 2: the card's one picker is the trend's). */
const DAY: Range = { preset: '24h' };
const metrics = [
  { value: 'tokens', label: 'Tokens / hour' },
  { value: 'requests', label: 'Requests / min' },
] as const;

export function TrafficPulse({
  traffic,
  paused,
  active,
  connected,
  forecast,
  outputPaused = paused,
}: {
  traffic?: TrafficPulseData;
  paused: boolean;
  active: boolean;
  connected: boolean;
  /** Draws this hour's estimated remainder on Output by hour. */
  forecast?: Forecast;
  /** Output by hour stops reading while the screen is hidden. */
  outputPaused?: boolean;
}) {
  const [metric, setMetric] = useState<'tokens' | 'requests'>('tokens');
  const [range, setRange] = useState<Range>({ preset: '1h' });
  // One rolling window (redesign pass 2 cut the window menu): the same 60 s as the hero.
  const windowSeconds = '60';
  const reading = trafficReading(traffic, metric);
  const field = metric === 'tokens' ? 'tokensPerSecond' : 'requestsPerMinute';
  const live = connected && traffic?.status === 'live';
  const rate = live ? (reading?.windows[windowSeconds]?.rate ?? null) : null;
  const reference = trafficRate(traffic?.baseline?.[field]);
  const comparison = reference != null && reference > 0;
  const guide = metric === 'tokens' ? 20 : 6;
  const ratio = rate == null ? null : rate / (comparison ? reference : guide);
  const key = `${reading?.streamId}:${metric}:${windowSeconds}:${reference}`;
  const previous = useRef({ key, scale: 4 });
  const dial = pulseDial(
    ratio,
    previous.current.key === key ? previous.current.scale : 4,
  );
  previous.current = { key, scale: dial.scale };
  const tokens = metric === 'tokens';
  const unit = tokens ? 'tokens / hour' : 'requests / min';
  // The reading as shown: tokens per hour ("44,280"), or requests per minute ("1.25").
  const shown = (value: number | null | undefined, decimals = 2) =>
    tokens
      ? value == null || !Number.isFinite(value)
        ? '—'
        : tokensPerHourLabel(value * PER_HOUR)
      : num(value, decimals);
  const color = comparison ? dial.color : 'var(--c-91bcff)';
  const referenceSeconds =
    traffic?.baseline?.[
      metric === 'tokens' ? 'tokensSeconds' : 'requestsSeconds'
    ] ?? 0;
  const label = paused
    ? 'View paused'
    : !connected
      ? 'Reconnecting'
      : traffic?.status === 'live'
        ? rate == null
          ? 'Counter unavailable'
          : rate === 0
            ? 'No traffic'
            : 'Live traffic'
        : traffic?.status === 'warming'
          ? 'Building a reading'
          : 'Waiting for traffic while serving';
  return (
    <section className="panel traffic-pulse" aria-label="Live traffic pulse">
      {/* Redesign pass 2: the title with the card's one period picker, then one segmented
          metric. */}
      <div className="traffic-pulse-heading">
        <div>
          <h2>Traffic</h2>
          <span className="small muted">{label}</span>
        </div>
        <RangePicker
          value={range}
          onChange={setRange}
          label={`${metric === 'tokens' ? 'Output tokens' : 'Completed requests'} chart date range`}
        />
      </div>
      <Segmented
        label="Traffic pulse metric"
        value={metric}
        onChange={setMetric}
        options={metrics}
      />
      <div className="traffic-pulse-layout">
        <div
          className="pulse-instrument"
          style={{ '--pulse-color': color } as CSSProperties}
        >
          <svg
            className="pulse-gauge"
            viewBox="0 0 300 172"
            role="img"
            aria-label={`Traffic: ${shown(rate)} ${unit}`}
          >
            <path
              className="pulse-arc-track"
              d="M 32 142 A 118 118 0 0 1 268 142"
              pathLength="100"
            />
            <path
              className="pulse-arc-value"
              d="M 32 142 A 118 118 0 0 1 268 142"
              pathLength="100"
              strokeDasharray={`${dial.fraction * 100} 100`}
            />
            {Array.from({ length: 11 }, (_, i) => {
              const angle = Math.PI - (i / 10) * Math.PI;
              return (
                <line
                  key={i}
                  x1={150 + Math.cos(angle) * 100}
                  y1={142 - Math.sin(angle) * 100}
                  x2={150 + Math.cos(angle) * 90}
                  y2={142 - Math.sin(angle) * 90}
                  className="pulse-tick"
                />
              );
            })}
            <line
              x1="150"
              y1="142"
              x2="56"
              y2="142"
              className={`pulse-needle ${rate == null ? 'inactive' : ''}`}
              style={{ transform: `rotate(${dial.fraction * 180}deg)` }}
            />
            <circle cx="150" cy="142" r="6" fill="currentColor" />
            <text x="30" y="167" textAnchor="middle">
              0
            </text>
            <text x="267" y="167" textAnchor="middle">
              {comparison
                ? `${num(dial.scale)}×`
                : tokens
                  ? tokensPerHourLabel(dial.scale * guide * PER_HOUR, true)
                  : num(dial.scale * guide)}
            </text>
          </svg>
          <div className="pulse-rate">
            <strong>{shown(rate)}</strong>
            <span>{unit}</span>
          </div>
          <p className="traffic-comparison">
            {comparison && ratio != null
              ? `${num(ratio, 2)}× earlier in this session`
              : 'This Mac, last 60 s'}
          </p>
        </div>
        <RateTrend
          pulse={reading}
          paused={paused}
          active={active}
          connected={connected}
          windowSeconds={windowSeconds}
          range={range}
          onRangeChange={setRange}
          reference={reference == null ? null : tokens ? reference * PER_HOUR : reference}
          scale={tokens ? PER_HOUR : 1}
          color={color}
          historyEndpoint={`/api/traffic-history?metric=${metric}`}
          title={metric === 'tokens' ? 'Output tokens' : 'Completed requests'}
          unit={unit}
          format={
            tokens
              ? (value) =>
                  value == null || !Number.isFinite(value)
                    ? '—'
                    : tokensPerHourLabel(value, true)
              : num
          }
          readingDecimals={2}
          minimum={tokens ? PER_HOUR : 0.1}
          maxSourceGap={10}
          compact
          minDecimals={0}
          showRange={false}
          rateUnit={tokens ? '/h' : '/min'}
        />
      </div>
      {/* Output by hour folded in (redesign pass 2), then the rare detail. */}
      <StdRows foot>
        <LazyFold
          id="output"
          label="Output by hour"
          line="Tokens this Mac wrote each hour, last 24 hours"
        >
          <HourlyOutputChart
            range={DAY}
            paused={outputPaused}
            forecast={forecast}
          />
        </LazyFold>
        <FoldRow className="traffic-method" label="How traffic is measured">
          <p>
            {traffic?.models.map(shortModel).join(' + ') || 'Current model'}:
            completed requests and output, not earnings, over the last 60
            seconds while serving. Loading and missing readings leave gaps.
          </p>
          <p>
            {comparison
              ? `The dial compares with ${shown(reference)} ${unit}, across ${num(referenceSeconds / 60, 1)} earlier minutes serving in this session.`
              : 'The dial shows a plain scale until this session has five earlier minutes serving.'}
          </p>
        </FoldRow>
      </StdRows>
    </section>
  );
}
