'use client';
import { useEffect, useState, type ReactNode } from 'react';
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
import { startChartPolling } from '@/lib/chart-polling';
import { centsText } from '@/lib/model-pay';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { Button } from '@/components/ui/button';
import { LazyFold } from './lazy-fold';
import { FoldRow, StdRows } from './std-rows';
import {
  bounds,
  Choice,
  money,
  num,
  RangePicker,
  shortModel,
  type Range,
} from './shared';

type Point = { at: number; [key: string]: number | null };
type Detail = {
  model: string;
  from: number;
  to: number;
  coverageStart: number | null;
  coverageEnd: number | null;
  samples: Point[];
  localSamples: Point[];
  markers: { at: number; kind: string; model: string }[];
  bucketSeconds: number;
  localBucketSeconds: number;
};
const stamp = (at: number | null | undefined) =>
  at == null
    ? 'Not yet recorded'
    : new Date(at * 1000).toLocaleString([], {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      });
const finite = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);
/** Pay per hour reads in cents, as on the rest of Analysis (polish 1.62); the readings carry
 * USD, converted here for display only. */
const cents = (usd: unknown) => (finite(usd) ? centsText(usd * 100) : '—');

export function useStudy<T>(
  path: string,
  range: Range,
  paused: boolean,
  valid: (d: T) => boolean,
  intervalMs = 60000,
) {
  const key = JSON.stringify([path, range]);
  const [saved, setSaved] = useState<{ key: string; data: T } | null>(null);
  const [failure, setFailure] = useState<{ key: string; error: string } | null>(
    null,
  );
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible || (paused && saved?.key === key)) return;
    return startChartPolling({
      load: async (signal) => {
        const b = bounds(range);
        const res = await fetch(
          `${path}${path.includes('?') ? '&' : '?'}from=${b.start}&to=${b.end}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('History is unavailable.');
        const d = (await res.json()) as T;
        if (!valid(d)) throw Error('Incomplete history response.');
        return d;
      },
      onValue: (data) => {
        setSaved({ key, data });
        setFailure(null);
      },
      onError: (e) => setFailure({ key, error: e.message }),
      intervalMs,
      repeat: !paused,
    });
  }, [key, paused, active, visible]);
  return {
    data: saved?.key === key ? saved.data : null,
    error: failure?.key === key ? failure.error : '',
  };
}
const validDetail = (d: Detail) =>
  !!d &&
  typeof d.model === 'string' &&
  Array.isArray(d.samples) &&
  d.samples.every((p) => p && finite(p.at)) &&
  Array.isArray(d.localSamples) &&
  d.localSamples.every((p) => p && finite(p.at)) &&
  Array.isArray(d.markers);
export function StudyChart({
  data,
  series,
  from,
  to,
  unit,
  height = 190,
  markers = [],
  syncId,
  centsPerHour = false,
}: {
  data: Point[];
  series: { key: string; label: string; color: string; faint?: boolean }[];
  from: number;
  to: number;
  unit: string;
  height?: number;
  markers?: Detail['markers'];
  syncId: string;
  /** The values are USD per hour, read as ¢/h like the rest of Analysis (display only). */
  centsPerHour?: boolean;
}) {
  const active = useScreenActive(),
    visible = usePageVisible();
  // Macs and requests are counted whole ("405 Macs serving", never 405.3).
  const precision =
    unit.includes('USD') || unit.startsWith('score')
      ? 3
      : unit === 'requests'
        ? 0
        : 1;
  const last = series
    .filter((s) => !s.faint)
    .map((s) => ({ s, p: [...data].reverse().find((p) => finite(p[s.key])) }));
  const plotted: Point[] = data.length
    ? [{ at: from }, ...data, { at: to }]
    : [];
  return (
    <div className="research-chart-block">
      <div className="research-end-labels">
        {last.map(({ s, p }) => (
          <span key={s.key} style={{ color: s.color }}>
            <i style={{ background: s.color }} />
            {s.label}{' '}
            <strong>
              {centsPerHour ? cents(p?.[s.key]) : num(p?.[s.key], precision)}
            </strong>
          </span>
        ))}
      </div>
      <div
        style={{ height, minWidth: 0 }}
        aria-label={series
          .filter((s) => !s.faint)
          .map((s) => s.label)
          .join(', ')}
      >
        {active && visible && plotted.length > 0 ? (
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 500, height }}
          >
            <LineChart
              data={plotted}
              syncId={syncId}
              syncMethod="value"
              margin={{ left: -14, right: 12, top: 8, bottom: 0 }}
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
                allowDataOverflow
                axisLine={false}
                tickLine={false}
                minTickGap={55}
                tick={{ fill: 'var(--c-96a6b8)', fontSize: 11 }}
                tickFormatter={(v) =>
                  new Date(v * 1000).toLocaleString(
                    [],
                    to - from > 86400
                      ? { month: 'short', day: 'numeric' }
                      : { hour: 'numeric', minute: '2-digit' },
                  )
                }
              />
              <YAxis
                width={64}
                axisLine={false}
                tickLine={false}
                tick={{ fill: 'var(--c-96a6b8)', fontSize: 11 }}
                tickFormatter={(v) =>
                  centsPerHour
                    ? cents(v)
                    : unit.includes('USD')
                      ? money(v)
                      : num(v, 1)
                }
              />
              <Tooltip
                contentStyle={{
                  background: 'var(--c-171d27)',
                  border: '1px solid var(--c-354153)',
                  borderRadius: 10,
                  fontSize: 12,
                }}
                labelFormatter={(v) => stamp(Number(v))}
                formatter={(v, n) => [
                  centsPerHour
                    ? `${cents(Number(v))}/h`
                    : `${num(Number(v), unit.includes('USD') ? 4 : precision)} ${unit}`,
                  n,
                ]}
              />
              {markers
                .filter((m) => m.kind === 'switching')
                .slice(-8)
                .map((m) => (
                  // Switch starts: neutral, since purple is typical or forecast only.
                  <ReferenceLine
                    key={m.at}
                    x={m.at}
                    stroke="var(--muted-foreground)"
                    strokeOpacity={0.5}
                    strokeDasharray="3 4"
                  />
                ))}
              {series.map((s) => (
                <Line
                  key={s.key}
                  dataKey={s.key}
                  name={s.label}
                  stroke={s.color}
                  strokeOpacity={s.faint ? 0.22 : 1}
                  strokeWidth={s.faint ? 1 : 2}
                  dot={({ cx, cy, index }) => {
                    const i = index ?? -1;
                    return !s.faint &&
                      finite(cx) &&
                      finite(cy) &&
                      finite(plotted[i]?.[s.key]) &&
                      !finite(plotted[i - 1]?.[s.key]) &&
                      !finite(plotted[i + 1]?.[s.key]) ? (
                      <circle
                        className="research-isolated-dot"
                        key={i}
                        cx={cx}
                        cy={cy}
                        r={3}
                        fill={s.color}
                      />
                    ) : (
                      <g key={i} />
                    );
                  }}
                  connectNulls={false}
                  isAnimationActive={false}
                  type="linear"
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <div className="empty">Waiting for observed data.</div>
        )}
      </div>
      <small className="muted">
        {unit} · local time · latest observed values above
      </small>
    </div>
  );
}

function SupplyDemand({
  paused,
  models,
  first,
  lab,
}: {
  paused: boolean;
  /** The models to choose from, in Analysis' order (best pay now first). */
  models: string[];
  /** The one it opens on: the model this Mac serves, else the first. */
  first: string | null;
  /** The personal edition's forecast lab, a fold at the card's foot. */
  lab?: ReactNode;
}) {
  const [range, setRange] = useState<Range>({ preset: '1h' });
  const model = first || models[0] || 'gemma-4-26b-qat-4bit';
  const { data, error } = useStudy<Detail>(
    `/api/network/model-detail?model=${encodeURIComponent(model)}`,
    range,
    paused,
    validDetail,
  );
  const b = bounds(range);
  const from =
    range.preset === 'all'
      ? (data?.coverageStart ?? b.start)
      : (data?.from ?? b.start);
  const to = data?.to ?? b.end;
  const latest = data?.samples.filter((p) => finite(p.pressure)).at(-1);
  // This Mac's paid rate over the period: the mean of its recorded steps (gaps left out).
  const paid = (data?.localSamples ?? [])
    .map((p) => p.usdPerWarmHour)
    .filter(finite);
  const localData = (data?.localSamples ?? []).some(
    (p) => finite(p.usdPerWarmHour) || finite(p.requestsPerMinute),
  );
  const paidAverage = paid.length
    ? paid.reduce((sum, v) => sum + v, 0) / paid.length
    : null;
  return (
    <section
      id="demand-reach"
      className="panel research-panel demand-reach-card"
      aria-label="Is demand reaching your Mac?"
    >
      {/* Redesign pass 2: a card on Activity. The title with its one period picker, then the
          answer: the network's load on the model, and what this Mac was paid meanwhile. */}
      <div className="panel-heading">
        <div>
          <h2>Is demand reaching your Mac?</h2>
        </div>
        <RangePicker
          value={range}
          onChange={setRange}
          label="Supply and demand range"
        />
      </div>
      <p className="card-answer">
        {data ? (
          <>
            <strong>{shortModel(model)}</strong>: load{' '}
            {finite(latest?.pressure) ? num(latest.pressure, 2) : 'unknown'} now
            {/* This Mac's pay only from its own matched minutes; none matched is not "no
                paid time" (the 1.62 review: it said so while the home said "paid just now"). */}
            {paidAverage != null
              ? `; this Mac was paid ≈${cents(paidAverage)}/h serving in this period.`
              : '.'}
          </>
        ) : error ? (
          'Network demand isn’t loaded.'
        ) : (
          'Reading saved network history…'
        )}
      </p>
      {error && (
        <p className="notice" role="status">
          {error}{' '}
          {paused
            ? 'Resume the live view to retry.'
            : 'Retrying automatically.'}{' '}
          {data ? 'Showing saved values for this selection.' : ''}
        </p>
      )}
      {/* Oct 30 pass (Andrew): the network's per-model chart and model picker left; Analysis ›
          Network › Demand over time has every model's demand. This card keeps this Mac's model. */}
      {/* This Mac's two charts only when it has readings in the range: the answer above
          already says when it has none. */}
      {localData && (
        <div className="research-local">
          <div>
            <h3>This Mac · paid ¢/h</h3>
            <StudyChart
              data={data?.localSamples ?? []}
              series={[
                {
                  key: 'usdPerWarmHour',
                  label: 'Confirmed inference',
                  color: 'var(--c-82efb5)',
                },
              ]}
              from={from}
              to={to}
              unit="¢ per hour serving"
              centsPerHour
              markers={data?.markers}
              syncId="demand-study"
            />
          </div>
          <div>
            <h3>This Mac · requests served</h3>
            <StudyChart
              data={data?.localSamples ?? []}
              series={[
                {
                  key: 'requestsPerMinute',
                  label: 'Local requests',
                  color: 'var(--c-91bcff)',
                },
              ]}
              from={from}
              to={to}
              unit="requests / minute serving"
              markers={data?.markers}
              syncId="demand-study"
            />
          </div>
        </div>
      )}
      <StdRows foot>
        {!!data?.markers.length && (
          <FoldRow
            label="Model changes in this period"
            line={`${data.markers.length} on the charts as markers`}
          >
            {data.markers
              .slice(-12)
              .reverse()
              .map((m) => (
                <p className="footnote" key={`${m.at}:${m.kind}`}>
                  {stamp(m.at)} · {m.kind} · {shortModel(m.model)}
                </p>
              ))}
          </FoldRow>
        )}
        <FoldRow label="How this is counted" line="Steps and saved history">
          <p>
            The network in 15-minute averages; this Mac in{' '}
            {num((data?.localBucketSeconds ?? 300) / 60)}-minute steps. Idle
            time serving counts; gaps stay blank.
          </p>
          <p>
            Network history begins {stamp(data?.coverageStart)}. Latest snapshot{' '}
            {stamp(data?.coverageEnd)}.
          </p>
          {data?.coverageStart != null && data.coverageStart > from && (
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                setRange({
                  preset: 'custom',
                  start: data.coverageStart!,
                  end: to,
                })
              }
            >
              Fit available history
            </Button>
          )}
        </FoldRow>
        {lab}
      </StdRows>
    </section>
  );
}

/** Analysis › Activity (redesign pass 2): is the network's demand for a model reaching this
 * Mac (Supply & demand), as a card; on the personal edition the forecast lab is a fold at its
 * foot. Its charts read only while Activity shows (useStudy). */
export function DemandReach({
  paused,
  models,
  first,
}: {
  paused: boolean;
  models: string[];
  first: string | null;
}) {
  const active = useScreenActive();
  // The forecast lab exists only in the personal edition; ask once, when the screen shows.
  const [personal, setPersonal] = useState(false);
  useEffect(() => {
    if (!active || personal) return;
    const c = new AbortController();
    fetch('/api/predictive-lab', { cache: 'no-store', signal: c.signal })
      .then((r) => (r.ok ? (r.json() as Promise<{ enabled?: boolean }>) : null))
      .then((p) => setPersonal(p?.enabled === true))
      .catch(() => {});
    return () => c.abort();
  }, [active, personal]);
  return (
    <SupplyDemand
      paused={paused}
      models={models}
      first={first}
      lab={
        personal ? (
          <LazyFold
            label="Forecast & portfolio lab"
            line="Experimental demand forecasts and model pairs"
          >
            <PredictiveLabPanel paused={paused} />
          </LazyFold>
        ) : null
      }
    />
  );
}

type LabForecast = {
  minutes: number;
  prediction: number | null;
  baseline: number;
  trainingWindows: number;
  income: {
    usdPerWarmHour: number | null;
    observedHours: number;
    dates: number;
    status: string;
    assumption: string;
  } | null;
};
type LabModel = {
  id: string;
  available: boolean;
  observed: { pressure: number };
  forecasts: LabForecast[];
};
type Portfolio = {
  id: string;
  members: string[];
  hours: number;
  usd: number;
  observedUSDPerHour: number;
  blocks: number;
  days: number;
  stddevUSDPerHour: number | null;
  status: string;
  perModel: Record<string, { usd: number }>;
};
type Lab = {
  enabled: boolean;
  version: string;
  fresh: boolean;
  observations: number;
  latest: { origin: number; models: LabModel[] } | null;
  accuracy: {
    minutes: number;
    windows: number;
    mae: number | null;
    baselineMAE: number | null;
    improvementPercent: number | null;
  }[];
  portfolios: Portfolio[];
};
const validLab = (d: Lab) =>
  !!d &&
  d.enabled === true &&
  typeof d.version === 'string' &&
  Array.isArray(d.accuracy) &&
  d.accuracy.every(
    (a) =>
      finite(a.minutes) &&
      finite(a.windows) &&
      (a.mae == null || finite(a.mae)) &&
      (a.baselineMAE == null || finite(a.baselineMAE)),
  ) &&
  Array.isArray(d.portfolios) &&
  d.portfolios.every(
    (p) =>
      typeof p.id === 'string' &&
      Array.isArray(p.members) &&
      p.members.every((m) => typeof m === 'string') &&
      p.perModel &&
      typeof p.perModel === 'object' &&
      finite(p.hours) &&
      finite(p.observedUSDPerHour),
  ) &&
  (!d.latest ||
    (finite(d.latest.origin) &&
      Array.isArray(d.latest.models) &&
      d.latest.models.every(
        (m) =>
          typeof m.id === 'string' &&
          m.observed &&
          finite(m.observed.pressure) &&
          Array.isArray(m.forecasts) &&
          m.forecasts.every(
            (f) =>
              finite(f.minutes) &&
              finite(f.baseline) &&
              (f.prediction == null || finite(f.prediction)) &&
              (!f.income ||
                f.income.usdPerWarmHour == null ||
                finite(f.income.usdPerWarmHour)),
          ),
      )));

function PredictiveLabPanel({ paused }: { paused: boolean }) {
  const [range, setRange] = useState<Range>({ preset: '30d' }),
    [model, setModel] = useState('');
  const { data, error } = useStudy<Lab>(
    '/api/predictive-lab',
    range,
    paused,
    validLab,
  );
  const rows = data?.latest?.models ?? [],
    selected =
      rows.find((m) => m.id === model) ??
      rows.find((m) => m.available) ??
      rows[0];
  return (
    <section
      className="panel predictive-lab"
      aria-label="Forecast and portfolio lab"
    >
      <div className="panel-heading">
        <div>
          <h2>Forecast and portfolio lab</h2>
        </div>
        <span
          className={`status-pill ${data?.fresh && !error ? 'good' : 'warn'}`}
        >
          {paused
            ? 'View paused'
            : data?.fresh && !error
              ? 'Shadow · collecting'
              : 'Waiting / saved'}
        </span>
      </div>
      <p className="footnote">
        Forecasts learn from past demand and run on this Mac with the phone
        closed. They do not control model selection. Earnings under future
        demand are conditional estimates, not guaranteed returns.
      </p>
      <div className="chart-toolbar">
        <RangePicker
          value={range}
          onChange={setRange}
          label="Forecast evaluation and portfolio range"
        />
        <Choice
          value={selected?.id ?? ''}
          onChange={setModel}
          label="Forecast model"
          options={rows.map((m) => ({ value: m.id, label: shortModel(m.id) }))}
        />
      </div>
      {error && (
        <p className="notice" role="alert">
          {error} Saved readings may be stale.
        </p>
      )}
      {!data && !error && (
        <p className="muted">Loading the local research trial…</p>
      )}
      {data && !data.latest && (
        <p className="muted">
          Waiting for the next quarter-hour checkpoint with an uninterrupted
          hour of demand readings. Earlier forecasts are never backfilled.
        </p>
      )}
      {selected && (
        <>
          <div className="predictive-heading">
            <h3>{shortModel(selected.id)}</h3>
            <span>
              {stamp(data?.latest?.origin)} · {!data?.fresh ? 'saved · ' : ''}
              {selected.available
                ? 'locally eligible'
                : 'not currently eligible for switching'}
            </span>
          </div>
          <div className="predictive-grid">
            {selected.forecasts.map((f) => (
              <article key={f.minutes}>
                <span className="eyebrow">
                  NEXT {f.minutes} MINUTES · MEAN DEMAND
                </span>
                <strong className="predictive-value">
                  {num(f.prediction, 2)} <small>Load</small>
                </strong>
                <p className="small">
                  Persistence comparison: {num(f.baseline, 2)}
                </p>
                <p className="footnote">
                  {f.prediction == null
                    ? 'Learning · needs 48 past hourly windows across three dates.'
                    : `${num(f.trainingWindows, 0)} past hourly windows · experimental regression`}
                </p>
                <div className="predictive-income">
                  <span>At predicted demand, if supply stays similar</span>
                  <strong>
                    {f.income?.usdPerWarmHour == null
                      ? 'Earnings unknown'
                      : `${cents(f.income.usdPerWarmHour)}/h serving`}
                  </strong>
                  <small>
                    {num(f.income?.observedHours, 1)} matched paid hours ·{' '}
                    {num(f.income?.dates, 0)} dates. Estimates leave out
                    switching and loading time.
                  </small>
                </div>
              </article>
            ))}
          </div>
        </>
      )}
      <h3>Does prediction beat staying with the recent average?</h3>
      <div className="predictive-grid">
        {data?.accuracy.map((a) => (
          <article key={a.minutes}>
            <strong>{a.minutes}-minute accuracy</strong>
            <p>
              {a.windows
                ? `${num(a.windows, 0)} settled model checkpoints`
                : 'Waiting for recorded forecasts to mature'}
            </p>
            <p className="small">
              Mean absolute error: {num(a.mae, 3)} · recent-average baseline:{' '}
              {num(a.baselineMAE, 3)}
            </p>
            <span className="footnote">
              {a.improvementPercent == null
                ? 'No measured improvement yet.'
                : `${num(Math.abs(a.improvementPercent), 1)}% ${a.improvementPercent >= 0 ? 'lower' : 'higher'} error. This is demand accuracy, not earnings uplift.`}
            </span>
          </article>
        ))}
      </div>
      <p className="footnote">
        Only hourly checkpoints with fully observed outcomes are scored, after a
        two-minute delay. Missing readings remain gaps. Models share network
        conditions, so checkpoint counts are not independent experiments.
      </p>
      <h3>One model or a pair?</h3>
      <p className="footnote">
        These are measured outcomes for each exact serving set; solo rates are
        never added to predict pair income.
      </p>
      <div className="predictive-portfolios">
        {data?.portfolios.map((p) => (
          <article key={p.id}>
            <div>
              <strong>{p.members.map(shortModel).join(' + ')}</strong>
              <small>
                {num(p.hours, 1)} verified hours serving · {num(p.blocks, 0)}{' '}
                complete 15-minute blocks ·{' '}
                {p.status === 'limited'
                  ? 'limited evidence'
                  : 'repeated observations'}
              </small>
            </div>
            <strong>
              {cents(p.observedUSDPerHour)}/h <small>serving, observed</small>
            </strong>
            <p className="footnote">
              Earnings variability:{' '}
              {p.stddevUSDPerHour == null
                ? 'not enough joint / repeated history'
                : `${cents(p.stddevUSDPerHour)}/h standard deviation`}
              .
            </p>
            {p.members.length > 1 && (
              <p className="footnote">
                {p.members
                  .map(
                    (m) =>
                      `${shortModel(m)}: ${money(p.perModel[m]?.usd)} confirmed`,
                  )
                  .join(' · ')}
              </p>
            )}
          </article>
        ))}
      </div>
      {data && !data.portfolios.some((p) => p.members.length > 1) && (
        <p className="notice">
          No verified pair history in this range. A joint earnings forecast and
          any reduction in variability remain unknown.
        </p>
      )}
      <p className="footnote">
        Variability needs 24 complete blocks across three dates. Different
        models ran at different times and demand levels; this report cannot
        establish that pairing causes higher or steadier earnings.
      </p>
    </section>
  );
}
