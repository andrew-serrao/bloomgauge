'use client';
// Analysis › Network › Network volume (Andrew, Oct 26): is the network's paying work drifting,
// and is it fewer requests or less work per request. Four lines as an index of their usual level
// (100), read every 5 minutes (lib/network-volume.ts, native/network_volume.py).
import { useEffect, useMemo, useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';
import { bounds, RangePicker, type Range } from './shared';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  actualText,
  latestIndex,
  readNetworkVolume,
  usualText,
  VOLUME_LINES,
  VOLUME_PRESETS,
  volumeHeadline,
  type NetworkVolume,
  type VolumeLine,
  type VolumeMarker,
} from '@/lib/network-volume';
import './network-volume.css';

const BUCKETS: Record<number, string> = {
  3600: 'hourly',
  7200: '2-hour',
  14400: '4-hour',
  43200: '12-hour',
  86400: 'daily',
};
const MARKS: Record<VolumeMarker['kind'], { color: string; label: string }> = {
  event: { color: 'var(--c-c3cfde)', label: 'Darkbloom change' },
  dip: { color: 'var(--c-f3c57e)', label: 'Output tokens halved' },
  burst: { color: 'var(--c-ff8d88)', label: 'Burst of short requests' },
};
/** The route's query for a picked period: presets and an open-ended custom period stay live. */
function query(range: Range) {
  const b = bounds(range);
  const parts = [`offset=${-new Date().getTimezoneOffset() * 60}`];
  if (range.preset !== 'all') parts.push(`from=${Math.floor(b.start)}`);
  if (range.preset === 'custom' && range.end)
    parts.push(`to=${Math.floor(range.end)}`);
  return parts.join('&');
}

const stamp = (at: number, hours: boolean) =>
  new Date(at * 1000).toLocaleString(
    [],
    hours
      ? { weekday: 'short', hour: 'numeric' }
      : { month: 'short', day: 'numeric' },
  );

export function NetworkVolumePanel({ paused }: { paused: boolean }) {
  const [range, setRange] = useState<Range>({ preset: '7d' });
  const key = JSON.stringify(range);
  const [hidden, setHidden] = useState<Set<VolumeLine>>(new Set());
  const [saved, setSaved] = useState<{
    key: string;
    data: NetworkVolume;
  } | null>(null);
  const [failure, setFailure] = useState('');
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible || (paused && saved?.key === key)) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(`/api/network/volume?${query(range)}`, {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('Network volume is unavailable.');
        return readNetworkVolume(await res.json());
      },
      onValue: (data) => {
        setSaved({ key, data });
        setFailure('');
      },
      onError: (e) => setFailure(e.message),
      intervalMs: 300000,
      repeat: !paused,
    });
  }, [range, key, paused, active, visible]);
  const data = saved?.key === key ? saved.data : null;
  const rows = useMemo(
    () =>
      data?.buckets.map((b) => ({
        at: (b.from + b.to) / 2,
        bucket: b,
        ...b.index,
      })) ?? [],
    [data],
  );
  const latest = data ? latestIndex(data) : null;
  const headline = data ? volumeHeadline(data) : null;
  const hasData = rows.some((r) => r.completion !== null);
  const hours = (data?.span ?? 0) <= 3 * 86400;
  // whole steps of 50 so the dashed 100 sits on a gridline
  const peak = Math.max(
    0,
    ...rows.flatMap((r) =>
      VOLUME_LINES.filter((l) => !hidden.has(l.key)).map((l) => r[l.key] ?? 0),
    ),
  );
  const top = Math.max(150, Math.ceil(peak / 50) * 50);
  const ticks = Array.from({ length: top / 50 + 1 }, (_, i) => i * 50);
  const from = data?.buckets[0]?.from ?? 0,
    to = data?.buckets[data.buckets.length - 1]?.to ?? 1;
  const usual = data ? usualText(data.span, data.usual.completion.from) : '';
  const marks = data?.markers ?? [];
  const toggle = (k: VolumeLine) =>
    setHidden((h) => {
      const next = new Set(h);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  return (
    <section
      className="panel network-volume"
      id="network-volume"
      aria-label="Paying work across Darkbloom vs. usual"
    >
      <div className="panel-heading">
        <div>
          <span className="network-volume-kicker">
            <i aria-hidden="true" />
            Live trend · updates every 5 min
          </span>
          <h2>
            Paying work across Darkbloom vs. usual
            <InfoTip label="About this chart">
              <strong>What it shows.</strong> How much work the whole Darkbloom
              network is doing right now compared with its usual level. Each
              line is an index: 100 is the average of the period before the one
              shown (for “Last 7d”, the week before), so 50 means half the usual
              and 150 means half again more.
              <br />
              <br />
              <strong>The lines.</strong> Output tokens (blue) are the text Macs
              write, the main paid work. Pay per Mac (green) is every model’s
              tokens at Darkbloom’s list price, divided by the Macs that had a
              model loaded: what an average Mac could earn, before Darkbloom’s
              share and cache-read discounts, so not your exact pay. Prompt
              tokens and requests (gray) show whether the change is in how many
              requests arrive or how much work each one asks for.
              <br />
              <br />
              <strong>The data.</strong> Requests and tokens come from
              Darkbloom’s public network series, which BloomGauge saves every
              minute while it runs. Pay per Mac comes from Darkbloom’s public
              models file and price list (published an hour or more late,
              available since Oct 22). Dashed lines mark Darkbloom changes found
              in the data, hours when output tokens fell under half their usual,
              and bursts of short spam-like requests.
              <br />
              <br />
              <strong>How to use it.</strong> Glance at the sentence on top:
              under 100 means less paid work than usual, over 100 more. A
              falling blue line with flat gray lines means the same number of
              requests asking for less work. If pay per Mac stays low for a day
              or more, expect lower earnings and check which models still pay in
              the cards below. Tap a line’s name to hide it; hover or tap the
              chart for exact figures.
            </InfoTip>
          </h2>
        </div>
        <div className="chart-toolbar">
          <RangePicker
            label="Period"
            value={range}
            onChange={setRange}
            presets={VOLUME_PRESETS}
          />
        </div>
      </div>
      {headline && (
        <p className="network-volume-answer" data-tone={headline.tone}>
          {headline.text}
        </p>
      )}
      {failure && (
        <p className="notice" role="status">
          {failure} {data ? 'Showing the last loaded report.' : ''}{' '}
          {paused ? 'Resume to retry.' : 'Retrying automatically.'}
        </p>
      )}
      {!data && !failure && (
        <p className="muted" role="status">
          Reading the network’s volume…
        </p>
      )}
      {data && !hasData && (
        <p className="muted">
          No network readings saved for this period yet. BloomGauge saves one
          every minute while it runs.
        </p>
      )}
      {data && hasData && (
        <>
          <p className="footnote network-volume-scale">
            Whole network, {BUCKETS[data.bucketSeconds] ?? 'daily'} buckets, 100
            = {usual}
          </p>
          <div
            className="network-volume-chart"
            role="img"
            aria-label={`Paying work across Darkbloom as an index, 100 = ${usual}. ${VOLUME_LINES.map((l) => `${l.label} ${latest?.[l.key] ? Math.round(latest[l.key]!.value) : 'no reading'}`).join(', ')}.`}
          >
            {active && visible && (
              <ResponsiveContainer
                width="100%"
                height="100%"
                minWidth={0}
                initialDimension={{ width: 600, height: 240 }}
              >
                <LineChart
                  data={rows}
                  margin={{ left: -18, right: 8, top: 8, bottom: 0 }}
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--c-27303c)"
                    strokeDasharray="2 6"
                  />
                  <XAxis
                    dataKey="at"
                    type="number"
                    domain={[from, to]}
                    axisLine={false}
                    tickLine={false}
                    minTickGap={40}
                    tick={{ fill: 'var(--c-96a6b8)', fontSize: 11 }}
                    tickFormatter={(v: number) => stamp(v, hours)}
                  />
                  <YAxis
                    width={48}
                    axisLine={false}
                    tickLine={false}
                    domain={[0, top]}
                    ticks={ticks}
                    tick={{ fill: 'var(--c-96a6b8)', fontSize: 11 }}
                  />
                  <ReferenceLine
                    y={100}
                    stroke="var(--c-96a6b8)"
                    strokeDasharray="4 4"
                    strokeOpacity={0.7}
                  />
                  {marks.map((m) => (
                    <ReferenceLine
                      key={`${m.kind}:${m.at}`}
                      x={m.at}
                      stroke={MARKS[m.kind].color}
                      strokeDasharray="2 4"
                      strokeOpacity={m.kind === 'event' ? 0.8 : 0.6}
                      label={
                        m.kind === 'event'
                          ? {
                              value: m.label,
                              position: 'insideTopLeft',
                              // every other label one line lower, so close events don't overlap
                              dy:
                                marks
                                  .filter((x) => x.kind === 'event')
                                  .indexOf(m) %
                                  2 ===
                                1
                                  ? 14
                                  : 0,
                              fill: 'var(--c-96a6b8)',
                              fontSize: 11,
                            }
                          : undefined
                      }
                    />
                  ))}
                  <Tooltip
                    cursor={{ stroke: 'var(--c-354153)' }}
                    content={({ active: on, payload }) => {
                      const b = on
                        ? (
                            payload?.[0]?.payload as
                              | { bucket: (typeof rows)[number]['bucket'] }
                              | undefined
                          )?.bucket
                        : undefined;
                      return b ? (
                        <div className="baseline-tooltip network-volume-tip">
                          <strong>
                            {new Date(b.from * 1000).toLocaleString([], {
                              weekday: 'short',
                              month: 'short',
                              day: 'numeric',
                              hour: 'numeric',
                            })}
                            {b.open ? ' (so far)' : ''}
                          </strong>
                          {marks
                            .filter((m) => m.at >= b.from && m.at < b.to)
                            .map((m) => (
                              <p
                                key={m.at + m.kind}
                                className="network-volume-mark"
                              >
                                {m.label}
                              </p>
                            ))}
                          {VOLUME_LINES.map((l) => (
                            <p key={l.key}>
                              <i style={{ background: l.color }} />
                              {l.label}{' '}
                              <b>
                                {b.index[l.key] === null
                                  ? '—'
                                  : Math.round(b.index[l.key]!)}
                              </b>{' '}
                              <small>
                                {actualText(l.key, b.values[l.key])}
                              </small>
                            </p>
                          ))}
                        </div>
                      ) : null;
                    }}
                  />
                  {[...VOLUME_LINES]
                    .reverse()
                    .map((l) =>
                      hidden.has(l.key) ? null : (
                        <Line
                          key={l.key}
                          dataKey={l.key}
                          name={l.label}
                          stroke={l.color}
                          strokeWidth={l.strong ? 2.25 : 1.25}
                          strokeOpacity={l.strong ? 1 : 0.8}
                          dot={false}
                          connectNulls={false}
                          isAnimationActive={false}
                          type="linear"
                        />
                      ),
                    )}
                </LineChart>
              </ResponsiveContainer>
            )}
          </div>
          <div
            className="network-volume-legend"
            role="group"
            aria-label="Lines shown"
          >
            {VOLUME_LINES.map((l) => {
              const v = latest?.[l.key];
              return (
                <button
                  key={l.key}
                  type="button"
                  aria-pressed={!hidden.has(l.key)}
                  onClick={() => toggle(l.key)}
                  data-strong={l.strong || undefined}
                >
                  <i style={{ background: l.color }} />
                  {l.label}
                  <b>{v ? Math.round(v.value) : '—'}</b>
                </button>
              );
            })}
          </div>
          {marks.length > 0 && (
            <p className="network-volume-keys">
              {(['event', 'dip', 'burst'] as const)
                .filter((k) => marks.some((m) => m.kind === k))
                .map((k) => (
                  <span key={k}>
                    <i style={{ borderColor: MARKS[k].color }} />
                    {MARKS[k].label}
                  </span>
                ))}
            </p>
          )}
        </>
      )}
    </section>
  );
}
