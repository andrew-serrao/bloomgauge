'use client';
import { memo, useEffect, useMemo, useState, type ReactNode } from 'react';
import { defaultDemandPicks } from '@/lib/demand-picks';
import { Check } from 'lucide-react';
import { startChartPolling } from '@/lib/chart-polling';
import { modelColor } from '@/lib/model-earnings';
import { distinctLabels } from '@/lib/model-label';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { FoldRow, StdRows } from './std-rows';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  bounds,
  Choice,
  num,
  RangePicker,
  TimeChart,
  type Range,
} from './shared';

export type Capacity = {
  id: string;
  ready: boolean;
  can_accept: boolean;
  routable_providers: number;
  warm_providers: number;
  running_providers: number;
  active_requests: number;
  queued_requests: number;
  aggregate_tps: number;
  estimated_ttft_ms: number;
};
type Metric = 'load' | 'active' | 'queued' | 'pressure' | 'share' | 'warm';
type Point = { at: number } & Record<Metric, number | null>;
type Demand = {
  id: string;
  averageLoad: number;
  averageActive: number;
  averageQueued: number;
  peakLoad: number;
  averagePressure: number | null;
  sharePercent: number | null;
  samples: number;
  first: number;
  last: number;
  coveragePercent: number;
  noWarmSamples: number;
  firstHalfAverage: number | null;
  lastHalfAverage: number | null;
  firstHalfCoverage: number;
  lastHalfCoverage: number;
  trendPercent: number | null;
  trendState: 'up' | 'down' | 'steady' | 'new' | 'insufficient';
  chart: Point[];
};
type DemandHistory = {
  models: Demand[];
  from: number;
  to: number;
  count: number;
  coverageStart: number | null;
  coverageEnd: number | null;
  bucketSeconds: number;
  comparison: {
    start: number;
    midpoint: number;
    end: number;
    minimumCoverage: number;
  };
};
const emptyCapacity: Capacity[] = [];
const emptySelection: string[] = [];
const metrics = [
  { value: 'load', label: 'Running + waiting requests' },
  { value: 'active', label: 'Running requests' },
  { value: 'queued', label: 'Waiting requests' },
  { value: 'pressure', label: 'Load (per Mac serving)' },
  { value: 'share', label: 'Share of requests (%)' },
  { value: 'warm', label: 'Macs serving' },
];
const date = (at: number) =>
  new Date(at * 1000).toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
const trend = (m?: Demand) =>
  !m || m.trendState === 'insufficient'
    ? 'More history needed'
    : m.trendState === 'new'
      ? 'Up from zero'
      : m.trendState === 'steady'
        ? 'Unchanged'
        : `${m.trendState === 'up' ? '+' : ''}${num(m.trendPercent, 1)}%`;

export const ModelDemandPanel = memo(function ModelDemandPanel({
  capacity,
  paused,
  more,
  hosting = null,
}: {
  capacity?: {
    status: string;
    updatedAt?: number;
    error?: string;
    data?: { models: Capacity[] };
  };
  paused: boolean;
  /** Folds that close the card after All models (Network's Activity by model), in the
   * card's period. */
  more?: (range: Range) => ReactNode;
  /** The models this Mac hosts (null until read): the chart opens on them (lib/demand-picks.ts). */
  hosting?: string[] | null;
}) {
  const [range, setRange] = useState<Range>({ preset: '1h' });
  const queryKey = JSON.stringify(range);
  const [saved, setSaved] = useState<{
    key: string;
    data: DemandHistory;
  } | null>(null);
  const [failure, setFailure] = useState<{
    key: string;
    message: string;
  } | null>(null);
  const data = saved?.key === queryKey ? saved.data : null;
  const error = failure?.key === queryKey ? failure.message : '';
  const active = useScreenActive();
  const { mobile } = useAppNavigation();
  const pageVisible = usePageVisible();
  // Opens on Load: Activity by model below opens on requests (polish 1.62).
  const [metric, setMetric] = useState<Metric>('pressure');
  const [selected, setSelected] = useState<string[] | null>(null);
  const [sort, setSort] = useState('average');
  const [query, setQuery] = useState('');
  const [now, setNow] = useState(() => Date.now() / 1000);

  useEffect(() => {
    if (!active || !pageVisible || (paused && saved?.key === queryKey)) return;
    return startChartPolling({
      load: async (signal) => {
        const b = bounds(range);
        const response = await fetch(
          `/api/network/models?from=${b.start}&to=${b.end}`,
          { signal, cache: 'no-store' },
        );
        if (!response.ok)
          throw new Error(
            `Demand history is unavailable (${response.status}).`,
          );
        const next = (await response.json()) as DemandHistory;
        if (
          !next ||
          !Array.isArray(next.models) ||
          !next.comparison ||
          !next.models.every(
            (row) =>
              row && typeof row.id === 'string' && Array.isArray(row.chart),
          )
        )
          throw new Error('Demand history returned an incomplete response.');
        return next;
      },
      onValue: (next) => {
        setSaved({ key: queryKey, data: next });
        setFailure(null);
        setNow(Date.now() / 1000);
      },
      onError: (error) => {
        setFailure({ key: queryKey, message: error.message });
        setNow(Date.now() / 1000);
      },
      intervalMs: 30000,
      repeat: !paused,
    });
  }, [queryKey, range, paused, active, pageVisible]);

  const current = capacity?.data?.models ?? emptyCapacity;
  const fresh =
    capacity?.status === 'ok' &&
    capacity.updatedAt != null &&
    now - capacity.updatedAt < 90;
  const rows = useMemo(() => {
    const live = new Map(current.map((m) => [m.id, m]));
    const saved = new Map((data?.models ?? []).map((m) => [m.id, m]));
    const score = (id: string) => {
      const m = saved.get(id),
        c = live.get(id);
      if (sort === 'now')
        return c ? c.active_requests + c.queued_requests : -Infinity;
      if (sort === 'queued') return m?.averageQueued ?? -Infinity;
      if (sort === 'pressure') return m?.averagePressure ?? -Infinity;
      if (sort === 'trend')
        return m?.trendState === 'new'
          ? Infinity
          : (m?.trendPercent ?? -Infinity);
      return m?.averageLoad ?? -Infinity;
    };
    return [...new Set([...live.keys(), ...saved.keys()])]
      .sort((a, b) => score(b) - score(a) || a.localeCompare(b))
      .map((id) => ({ id, live: live.get(id), saved: saved.get(id) }));
  }, [current, data, sort]);
  // The names the rest of Network uses, with the quantization where two variants share one.
  const name = useMemo(() => distinctLabels(rows.map((r) => r.id)), [rows]);
  const ranked = useMemo(() => (data?.models ?? []).map((m) => m.id), [data]);
  const picks = useMemo(
    () => (ranked.length ? defaultDemandPicks(ranked, hosting ?? []) : emptySelection),
    [ranked, hosting],
  );
  // Ranking changes must not replace the models being followed: the default is kept once this
  // Mac's models are known (until then it shows the top models and may still move to them).
  // (Set during render, React's pattern for state that follows props: no extra effect pass.)
  if (selected === null && hosting !== null && picks.length) setSelected(picks);
  const chosen = selected ?? picks;
  const series = chosen.map((id, i) => ({
    key: `model${i}`,
    label: name(id),
    color: modelColor(id),
  }));
  const chart = useMemo(() => {
    const points = new Map<
      number,
      { at: number; [key: string]: number | null }
    >();
    chosen.forEach((id, i) => {
      data?.models
        .find((m) => m.id === id)
        ?.chart.forEach((point) => {
          const row = points.get(point.at) ?? { at: point.at };
          row[`model${i}`] = point[metric];
          points.set(point.at, row);
        });
    });
    return [...points.values()].sort((a, b) => a.at - b.at);
  }, [data, chosen, metric]);
  const leader = data?.models[0];
  const rising = data?.models
    .filter((m) => m.trendPercent != null && m.trendPercent > 0)
    .sort((a, b) => b.trendPercent! - a.trendPercent!)[0];
  const visible = rows.filter((m) =>
    `${m.id} ${name(m.id)}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  function toggle(id: string) {
    setSelected((previous) => {
      const ids = previous ?? chosen;
      return ids.includes(id)
        ? ids.filter((x) => x !== id)
        : ids.length < 6
          ? [...ids, id]
          : ids;
    });
  }

  return (
    <section className="panel model-demand-panel">
      {/* Redesign pass 2: the title and the card's one period picker, then the answer. */}
      <div className="panel-heading">
        <div>
          <h2>Demand over time</h2>
        </div>
        <RangePicker
          value={range}
          onChange={setRange}
          label="Model demand date range"
          presets={['1h', '4h', '8h', '24h', '7d', '30d']}
        />
      </div>
      <p className="card-answer">
        {leader && leader.averageLoad > 0 ? (
          <>
            <strong>{name(leader.id)}</strong> had the most requests in this
            period
            {rising && rising.id !== leader.id
              ? `; ${name(rising.id)} grew most (${trend(rising)})`
              : ''}
            .
          </>
        ) : leader ? (
          'No requests sampled in this period yet.'
        ) : data ? (
          'History fills in while BloomGauge runs.'
        ) : (
          'Loading…'
        )}
      </p>
      <div className="chart-toolbar">
        <Choice
          value={metric}
          onChange={(value) => setMetric(value as Metric)}
          options={metrics}
          label="Model demand chart metric"
        />
      </div>
      {error && (
        <output className="notice">
          {error}{' '}
          {data ? 'Showing the last loaded history for this range.' : ''}{' '}
          {paused
            ? 'Resume the live view to retry.'
            : 'Retrying automatically.'}
        </output>
      )}
      {/* The chart's legend, then picking in the kit's one fold (redesign pass 2): every
          model is a toggle there, with the table closed (polish 1.62). */}
      {!!chosen.length && (
        <p className="demand-legend-line" aria-label="Models on the chart">
          {chosen.map((id) => (
            <span key={id} title={id}>
              <i
                className="demand-dot"
                style={{ background: modelColor(id) }}
                aria-hidden="true"
              />
              {name(id)}
            </span>
          ))}
        </p>
      )}
      <StdRows>
        <FoldRow
          label="Models on the chart"
          line={`${chosen.length} of 6. Tap one to add or remove it`}
          className="demand-pick-fold"
        >
          <div className="demand-legend">
            {rows.map(({ id }) => {
              const on = chosen.includes(id);
              return (
                <Button
                  key={id}
                  variant="outline"
                  size="sm"
                  className="demand-chip"
                  aria-pressed={on}
                  aria-label={on ? `Remove ${id} from comparison` : undefined}
                  onClick={() => toggle(id)}
                  disabled={!on && chosen.length >= 6}
                  title={id}
                >
                  {on && (
                    <span
                      className="demand-dot"
                      style={{ background: modelColor(id) }}
                    />
                  )}
                  <span>{name(id)}</span>
                  {on && <Check size={13} />}
                </Button>
              );
            })}
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                setSelected((data?.models ?? []).slice(0, 3).map((m) => m.id))
              }
              disabled={!data?.models.length}
            >
              Top 3 in range
            </Button>
          </div>
        </FoldRow>
      </StdRows>
      {chosen.length ? (
        <TimeChart
          key={`${queryKey}:${metric}:${chosen.join('|')}`}
          data={chart}
          series={series}
          height={mobile ? 220 : 280}
          unit={metric === 'share' ? '%' : ''}
          reference={
            metric === 'pressure'
              ? { y: 1, label: '1 request per Mac serving' }
              : undefined
          }
        />
      ) : (
        <div className="empty">Pick models above to compare their demand.</div>
      )}
      {/* Two short sentences at most (spec §2.5); the rest is with the table. Load is defined
          once on this screen, under Where the work is (Oct 30 pass). */}
      <p className="footnote demand-chart-note">
        {metric === 'pressure'
          ? 'The line marks Load 1.'
          : metric === 'share'
            ? 'Each model’s share of all network requests.'
            : metric === 'warm'
              ? 'Macs serving each model: supply ready for it.'
              : 'Requests running or waiting at each moment, not arrivals or finished jobs.'}{' '}
        Network demand doesn’t promise work or pay on your Mac.
      </p>
      {/* The table is one fold away (redesign pass 2, spec §3 Fold): the kit's one fold. */}
      <StdRows foot>
        <FoldRow
          label="All models"
          line="Averages, share and trend for this period"
          className="demand-table-fold"
        >
          <div className="chart-toolbar demand-table-toolbar">
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              type="search"
              aria-label="Search models"
              placeholder="Find a model…"
              className="demand-search"
            />
            <Choice
              value={sort}
              onChange={setSort}
              label="Sort model demand"
              options={[
                { value: 'average', label: 'Sort: average requests' },
                { value: 'now', label: 'Sort: requests now' },
                { value: 'queued', label: 'Sort: average waiting' },
                { value: 'trend', label: 'Sort: rising demand' },
                { value: 'pressure', label: 'Sort: load per Mac serving' },
              ]}
            />
          </div>
          <div className="network-table">
            <Table className="model-demand-table">
              <TableHeader>
                <TableRow>
                  <TableHead>
                    <span className="sr-only">Compare</span>
                  </TableHead>
                  <TableHead>Model</TableHead>
                  <TableHead className="numeric">
                    {fresh ? 'Now' : 'Last snapshot'}
                  </TableHead>
                  <TableHead className="numeric">Average requests</TableHead>
                  <TableHead className="numeric">Share</TableHead>
                  <TableHead className="numeric">Trend</TableHead>
                  <TableHead className="numeric">Load</TableHead>
                  <TableHead className="numeric">Serving / connected</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visible.map(({ id, live, saved }) => {
                  const colorIndex = chosen.indexOf(id);
                  return (
                    <TableRow key={id} data-selected={colorIndex >= 0}>
                      <TableCell>
                        <Checkbox
                          checked={colorIndex >= 0}
                          onCheckedChange={() => toggle(id)}
                          disabled={colorIndex < 0 && chosen.length >= 6}
                          aria-label={`Compare ${id}`}
                        />
                      </TableCell>
                      <TableCell className="demand-model-cell">
                        <button
                          className="demand-focus"
                          title={`View only ${id}`}
                          onClick={() => setSelected([id])}
                        >
                          {colorIndex >= 0 && (
                            <span
                              className="demand-dot"
                              style={{ background: modelColor(id) }}
                            />
                          )}
                          {name(id)}
                        </button>
                        <small>
                          {saved
                            ? `${num(saved.coveragePercent)}% range coverage · ${num(saved.samples)} readings`
                            : 'No readings in this range'}
                        </small>
                        <small
                          className={live?.can_accept ? 'connected' : 'muted'}
                        >
                          {!live
                            ? 'Absent from latest snapshot'
                            : `${live.can_accept ? 'Accepting work' : live.ready ? 'At capacity' : 'Not ready'}${!fresh ? ' · last snapshot' : ''}`}
                        </small>
                      </TableCell>
                      <TableCell
                        data-label={fresh ? 'Now' : 'Last snapshot'}
                        className="numeric"
                      >
                        <strong>
                          {live
                            ? num(live.active_requests + live.queued_requests)
                            : '—'}
                        </strong>
                        <small>
                          {live
                            ? `${num(live.active_requests)} running · ${num(live.queued_requests)} waiting`
                            : 'No current reading'}
                        </small>
                      </TableCell>
                      <TableCell
                        data-label="Average requests"
                        className="numeric"
                      >
                        <strong>{num(saved?.averageLoad, 1)}</strong>
                        <small>
                          {num(saved?.peakLoad)} peak ·{' '}
                          {num(saved?.averageQueued, 1)} waiting avg.
                        </small>
                      </TableCell>
                      <TableCell data-label="Share" className="numeric">
                        <strong>
                          {saved?.sharePercent != null
                            ? `${num(saved.sharePercent, 1)}%`
                            : '—'}
                        </strong>
                        <div className="demand-share-track">
                          <span
                            style={{
                              width: `${saved?.sharePercent ?? 0}%`,
                              background:
                                colorIndex >= 0
                                  ? modelColor(id)
                                  : 'var(--c-657d99)',
                            }}
                          />
                        </div>
                      </TableCell>
                      <TableCell data-label="Trend" className="numeric">
                        <strong
                          className={`demand-trend-${saved?.trendState ?? 'insufficient'}`}
                        >
                          {trend(saved)}
                        </strong>
                        {saved && saved.trendState !== 'insufficient' && (
                          <small>
                            {num(saved.firstHalfAverage, 1)} →{' '}
                            {num(saved.lastHalfAverage, 1)} avg.
                          </small>
                        )}
                      </TableCell>
                      <TableCell data-label="Load" className="numeric">
                        <strong>{num(saved?.averagePressure, 2)}</strong>
                        <small>
                          {saved?.noWarmSamples
                            ? `${num(saved.noWarmSamples)} readings with no Mac serving it`
                            : 'Range average'}
                        </small>
                      </TableCell>
                      <TableCell
                        data-label="Serving / connected"
                        className="numeric"
                      >
                        <strong>
                          {live
                            ? `${num(live.warm_providers)} / ${num(live.routable_providers)}`
                            : '—'}
                        </strong>
                        <small>
                          {live
                            ? `${live.aggregate_tps == null ? '—' : num(Math.round(live.aggregate_tps))} network tokens/s`
                            : 'No current reading'}
                        </small>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            {!visible.length && (
              <div className="empty">
                {query
                  ? 'No models match this search.'
                  : 'Waiting for model demand snapshots.'}
              </div>
            )}
          </div>
          <p className="footnote">
            {data && data.comparison.end > data.comparison.start
              ? `Trend compares ${date(data.comparison.midpoint)} to ${date(data.comparison.end)} with ${date(data.comparison.start)} to ${date(data.comparison.midpoint)}. `
              : ''}
            Each half needs 80% coverage.
          </p>
        </FoldRow>
        {more?.(range)}
      </StdRows>
    </section>
  );
});
