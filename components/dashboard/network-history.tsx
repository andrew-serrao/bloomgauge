'use client';
import { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { caveats, type NetworkView } from '@/lib/macs-like-yours';
import { levelRowFor, levelRowText } from '@/lib/network-estimate';
import {
  demandProfile,
  hourText,
  NETWORK_HISTORY_LABEL,
  PROFILE_DAYS,
  readDemandChart,
} from '@/lib/network-history';
import { useScreenActive } from './app-navigation';
import { money, num } from './shared';
import { OtherFigureTag } from './source-tag';

const dayLabel = (at: number) =>
  new Date(at * 1000).toLocaleDateString([], {
    month: 'short',
    day: 'numeric',
  });

/** Network history for one model this Mac has served little or not at all: demand across
 * Darkbloom by hour of day and by day (the collector's own readings, last 14 days), and what
 * Macs like yours made at each demand level (the network view). Labelled as the network's,
 * muted and dashed; display only. Used by the Demand tab's Historical demand view and History →
 * Demand & earnings. */
export function NetworkHistory({
  model,
  name,
  view,
  paused,
}: {
  model: string;
  name: string;
  view: NetworkView | null;
  paused: boolean;
}) {
  const [saved, setSaved] = useState<{ at: number; body: unknown } | null>(
    null,
  );
  const [error, setError] = useState('');
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible || (paused && saved)) return;
    return startChartPolling({
      load: async (signal) => {
        const to = Date.now() / 1000;
        const res = await fetch(
          `/api/network/models?from=${Math.floor(to - PROFILE_DAYS * 86400)}&to=${Math.floor(to)}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('Network history is unavailable right now.');
        return { body: (await res.json()) as unknown, at: to };
      },
      onValue: ({ body, at }) => {
        setSaved({ at, body });
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: 300000,
      repeat: !paused,
      issueContext: 'network',
    });
    // The response covers every model: a new model reads the saved one at once (below).
  }, [active, visible, paused]);
  const chart = useMemo(
    () => (saved ? readDemandChart(saved.body, model) : null),
    [saved, model],
  );
  const profile = useMemo(
    () =>
      chart && saved
        ? demandProfile(chart.chart, chart.bucketSeconds, saved.at)
        : null,
    [chart, saved],
  );
  // What Macs with the model loaded made at each demand level (the estimate's own sources). Rows
  // the site still counts the older way (Macs without it loaded too) are never used (Andrew,
  // Oct 3 and Oct 6).
  const level = useMemo(() => levelRowFor(model, view), [model, view]);
  const bins = level?.bins ?? [];
  const hours = profile?.hours.filter((h) => h.pressure != null) ?? [];
  const days = profile?.days.filter((d) => d.pressure != null) ?? [];
  return (
    <section className="network-history" aria-label={NETWORK_HISTORY_LABEL}>
      <div className="forecast-status network">{NETWORK_HISTORY_LABEL}</div>
      <p>
        How busy {name} has been across Darkbloom: requests waiting or running
        per warm Mac, from BloomGauge’s own readings over the last{' '}
        {PROFILE_DAYS} days, in your local time.
      </p>
      {!profile ? (
        <p className="small muted">{error || 'Loading network history…'}</p>
      ) : !hours.length && !days.length ? (
        <p className="small muted">
          Not enough network readings for {name} yet. Each hour of the day needs
          readings on 3 dates.
        </p>
      ) : (
        <>
          {hours.length > 0 && active && visible && (
            <>
              <div className="outlook-chart-heading">
                <strong>By hour of day</strong>
                <span>
                  {profile.busiest != null
                    ? `Busiest around ${hourText(profile.busiest)}`
                    : 'Typical level'}
                </span>
              </div>
              <div
                className="network-history-chart"
                role="img"
                aria-label={`${name} network demand by hour of day over the last ${PROFILE_DAYS} days, not this Mac’s.${profile.busiest != null ? ` Busiest around ${hourText(profile.busiest)}.` : ''}`}
              >
                <ResponsiveContainer
                  width="100%"
                  height="100%"
                  minWidth={0}
                  initialDimension={{ width: 600, height: 150 }}
                >
                  <BarChart
                    data={profile.hours}
                    margin={{ top: 8, right: 4, bottom: 0, left: 0 }}
                  >
                    <CartesianGrid
                      stroke="var(--c-263642)"
                      strokeDasharray="3 6"
                      vertical={false}
                    />
                    <XAxis
                      dataKey="hour"
                      tickFormatter={(h: number) =>
                        hourText(h).replace(' ', '')
                      }
                      tick={{ fill: 'var(--c-99aabd)', fontSize: 11 }}
                      interval={5}
                      tickLine={false}
                    />
                    <YAxis
                      width={34}
                      tick={{ fill: 'var(--c-99aabd)', fontSize: 11 }}
                      tickFormatter={(v: number) => num(v, 2)}
                      tickLine={false}
                      tickCount={3}
                    />
                    <Tooltip
                      cursor={{ fill: 'var(--c-ffffff07)' }}
                      content={({ active: on, payload }) => {
                        const h = on
                          ? (payload?.[0]?.payload as
                              | (typeof profile.hours)[number]
                              | undefined)
                          : undefined;
                        return h ? (
                          <div className="baseline-tooltip">
                            <strong>{hourText(h.hour)}</strong>
                            <p>
                              {h.pressure == null
                                ? `Readings on ${h.days} dates; 3 needed`
                                : `${num(h.pressure, 2)} per warm Mac (median of ${h.days} dates)`}
                            </p>
                            {h.pressure != null && (
                              <p>
                                {num(h.active, 0)} active · {num(h.queued, 0)}{' '}
                                queued · {num(h.warm, 0)} warm Macs
                              </p>
                            )}
                          </div>
                        ) : null;
                      }}
                    />
                    <Bar
                      dataKey="pressure"
                      isAnimationActive={false}
                      fill="var(--c-f3c57e)"
                      fillOpacity={0.35}
                      stroke="var(--c-f3c57e)"
                      strokeDasharray="2 2"
                      radius={[3, 3, 0, 0]}
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </>
          )}
          {days.length > 0 && (
            <>
              <div className="outlook-chart-heading">
                <strong>By day</strong>
                <span>Daily average per warm Mac</span>
              </div>
              <div
                className="network-history-days"
                role="list"
                aria-label={`${name} network demand by day, not this Mac’s`}
              >
                {days.map((d) => (
                  <span key={d.day} role="listitem">
                    <small>{dayLabel(d.at)}</small>
                    {num(d.pressure, 2)}
                  </span>
                ))}
              </div>
            </>
          )}
        </>
      )}
      {level && bins.length > 0 && (
        <>
          <div className="outlook-chart-heading">
            <strong>
              What Macs made with it loaded, by demand
            </strong>
            <span>
              {levelRowText(level)}{' '}
              <OtherFigureTag kind="curve" title={name} />
            </span>
          </div>
          <div
            className="network-history-days"
            role="list"
            aria-label={`What Macs with ${name} loaded made per hour at each demand level (requests per warm Mac), not this Mac`}
          >
            {bins.map((b) => (
              <span key={b.low} role="listitem">
                <small>
                  {b.high == null
                    ? `${num(b.low, 2)}+`
                    : `${num(b.low, 2)}–${num(b.high, 2)}`}{' '}
                  per Mac
                </small>
                {money(b.usd)}/hr
                {b.range && (
                  <small>
                    {money(b.range[0])}–{money(b.range[1])}
                  </small>
                )}
              </span>
            ))}
          </div>
        </>
      )}
      <p className="footnote">
        Network demand is how busy this model is across Darkbloom, not proof
        that this Mac would get its work.
        {bins.length > 0 ? ` ${caveats.listPrice}` : ''}
      </p>
    </section>
  );
}
