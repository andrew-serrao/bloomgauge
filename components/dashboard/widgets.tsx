'use client';
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { currencyAxisPrecision } from '@/lib/chart-precision';
import {
  creditSortOptions,
  creditPreferencesKey,
  readCreditPreferences,
  validCreditHistory,
  type CreditHistory,
} from '@/lib/credit-history';
import { type Forecast } from './forecast';
import { TimeBucketBar } from './time-bucket-bar';
import { InfoTip } from './info-tip';
import { SourceTag } from './source-tag';
import { useExpectedPay } from './use-expected-pay';
import { GAP_SENTENCE } from './pulse-hourly-bars';
import { useScreenActive } from './app-navigation';
import { FoldRow, StdRows } from './std-rows';
import { centsText } from '@/lib/model-pay';
import './earnings-detail.css';
import {
  cumulativeEarnings,
  projectedCumulative,
} from '@/lib/cumulative-earnings';
import {
  canBreakDownByModel,
  cumulativeForModels,
  ALL_EARNINGS,
  clipEarningsHours,
  earningsMetrics,
  earningsShares,
  filterEarningsHours,
  filterModelProjection,
  projectionOnExpected,
  hourlyRateRows,
  modelRateState,
  periodRate,
  projectedEarningsHour,
  modelColor,
  modelEarnings,
  UNATTRIBUTED,
} from '@/lib/model-earnings';
import { hourTooltipTitle, withHourProjection } from '@/lib/hourly-earnings';
import {
  earningsCoverage,
  hasRecovered,
  PARTIAL_TOTAL_DETAIL,
  partialTotalNote,
  RECOVERED_TOTAL_DETAIL,
  recoveredTotalNote,
} from '@/lib/earnings-coverage';
import { historyStartNote, type RecordedHistory } from '@/lib/history-start';
import {
  temperatureChartLabels,
  temperatureIn,
  temperatureSamples,
  temperatureSymbol,
  thermalBandLegend,
  type TemperatureUnit,
} from '@/lib/temperature';
import { useTemperatureUnit } from './temperature-setting';
import {
  Bar,
  Area,
  Line,
  ComposedChart,
  CartesianGrid,
  ResponsiveContainer,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  Pagination,
  PaginationContent,
  PaginationItem,
  PaginationNext,
  PaginationPrevious,
} from '@/components/ui/pagination';
import {
  bounds,
  Choice,
  HistoryNote,
  HistoryStartNote,
  money,
  num,
  RangePicker,
  shortModel,
  thermalBand,
  TimeChart,
  useHistory,
  type Range,
  plural,
} from './shared';
export type Hardware = {
  chip: string;
  cpuPercent: number | null;
  gpuPercent: number | null;
  memoryUsedGB: number | null;
  memoryTotalGB: number | null;
  compressedGB: number | null;
  swapGB: number | null;
  cpuTemp: number | null;
  gpuTemp: number | null;
  fanRPM: (number | null)[];
  thermal: string;
  processes: {
    pid: number;
    name: string;
    cpu: number;
    gpu?: number | null;
    memoryGB: number;
  }[];
};
export type Monitor = {
  revision?: string;
  hoursRevision?: string;
  liveCredits?: {
    status: string;
    added: number;
    detail: string;
    updatedAt?: number;
  };
  status: string;
  updatedAt: number | null;
  observedAt?: number;
  coverageStartedAt: number | null;
  gaps: number;
  /** Stretches with no credit record; `usd`: what the lifetime total says was earned in one. */
  coverageIntervals?: { start: number; end: number; usd?: number }[];
  hours: {
    at: number;
    usd: number;
    jobs: number;
    categories: Record<string, number>;
    categoryJobs?: Record<string, number>;
  }[];
};
function Meter({
  label,
  value,
  color,
  detail,
}: {
  label: string;
  value: number | null;
  color: string;
  detail: string;
}) {
  return (
    <div className="meter">
      <div>
        <span>{label}</span>
        <strong>
          {num(value, 1)}
          <small>%</small>
        </strong>
      </div>
      <div className="meter-track">
        <i
          style={{
            width: `${Math.min(100, Math.max(0, value ?? 0))}%`,
            background: color,
          }}
        />
      </div>
      <p>{detail}</p>
    </div>
  );
}
const temperatureSeries = (unit: TemperatureUnit) => {
  const labels = temperatureChartLabels(unit);
  return [
    { key: 'cpuTemp', label: labels.cpu, color: 'var(--c-a995ff)' },
    { key: 'gpuTemp', label: labels.gpu, color: 'var(--c-f3c57e)' },
  ];
};
// The ledger is hourly, so a window under an hour cannot be read from it (Overview's Last hour
// is exact).
const EARNINGS_RANGES = [
  '1h',
  '4h',
  '8h',
  '12h',
  '24h',
  '3d',
  '7d',
  '30d',
  'all',
  'custom',
];
const loadSeries = [
  { key: 'cpuPercent', label: 'CPU', color: 'var(--c-a995ff)' },
  { key: 'gpuPercent', label: 'GPU', color: 'var(--c-87b9ff)' },
];
const memorySeries = [
  { key: 'memoryUsedGB', label: 'Memory', color: 'var(--c-82efb5)' },
];
function HardwareHistory({ paused }: { paused: boolean }) {
  const [range, setRange] = useState<Range>({ preset: '5m' }),
    [metric, setMetric] = useState('temperature');
  const { data, error } = useHistory(range, paused);
  const unit = useTemperatureUnit(),
    labels = temperatureChartLabels(unit);
  const temperatures = useMemo(() => temperatureSeries(unit), [unit]),
    samples = useMemo(
      () => temperatureSamples(data?.samples ?? [], unit),
      [data?.samples, unit],
    );
  const series =
    metric === 'temperature'
      ? temperatures
      : metric === 'load'
        ? loadSeries
        : memorySeries;
  return (
    <div className="hardware-history">
      <div className="chart-toolbar">
        <Choice
          label="Hardware chart"
          value={metric}
          onChange={setMetric}
          options={[
            { value: 'temperature', label: labels.option },
            { value: 'load', label: 'CPU & GPU %' },
            { value: 'memory', label: 'Memory GB' },
          ]}
        />
        <RangePicker
          value={range}
          onChange={setRange}
          label="Hardware history range"
        />
      </div>
      <div className="chart-legend">
        {series.map((s) => (
          <span key={s.key}>
            <i style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>
      <TimeChart
        key={`${JSON.stringify(range)}:${metric}`}
        data={samples}
        series={series}
        unit={
          metric === 'temperature'
            ? labels.suffix
            : metric === 'load'
              ? '%'
              : ' GB'
        }
        height={230}
      />
      <HistoryNote data={data} error={error} />
    </div>
  );
}
/** A temperature band's colour: the band's own colour, as before the redesign (Andrew, Oct 20). */
const bandTone = (celsius: number | null | undefined) =>
  thermalBand(celsius).color;

/** More › This Mac › Hardware (pass 2: a kit card, a plain title, no eyebrow or slogan): the
 * meters, the two temperatures as kit stats, and the history one fold away. */
export function HardwareCard({
  h,
  paused,
}: {
  h: Hardware | undefined;
  paused: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const ram = h?.memoryTotalGB,
    mem = h?.memoryUsedGB;
  const unit = useTemperatureUnit();
  const temps = [
    { label: 'CPU temperature', celsius: h?.cpuTemp },
    { label: 'GPU temperature', celsius: h?.gpuTemp },
  ].filter((t) => !h || t.celsius != null);
  const alert = h?.thermal === 'Serious' || h?.thermal === 'Critical';
  return (
    <section
      className={`panel hardware-panel ${alert ? 'thermal-alert' : ''}`}
      aria-labelledby="hardware-title"
    >
      <h2 id="hardware-title" className="std-card-title">
        Hardware
      </h2>
      <Meter
        label="CPU"
        value={h?.cpuPercent ?? null}
        color="var(--c-a995ff)"
        detail="Whole machine · all cores"
      />
      <Meter
        label="GPU"
        value={h?.gpuPercent ?? null}
        color="var(--c-87b9ff)"
        detail="Apple GPU device utilization"
      />
      <Meter
        label="Unified memory"
        value={mem != null && ram ? (mem / ram) * 100 : null}
        color="var(--c-f3c57e)"
        detail={`${num(mem, 1)} of ${num(ram)} GB · ${num(h?.compressedGB, 1)} GB compressed · ${num(h?.swapGB, 1)} GB swap`}
      />
      {/* No sensors on this Mac: no temperatures, no fan line (TRIM-UI: hide what doesn't
          apply). */}
      {temps.length > 0 && (
        <dl className="std-stats hardware-temps">
          {temps.map((t) => (
            <div key={t.label}>
              <dt>{t.label}</dt>
              <dd style={{ color: bandTone(t.celsius) }}>
                {num(temperatureIn(t.celsius, 'C', unit), 1)}
                {temperatureSymbol(unit)}
              </dd>
              <small style={{ color: bandTone(t.celsius) }}>
                {thermalBand(t.celsius).label}
              </small>
            </div>
          ))}
          <div>
            <dt>Thermal pressure</dt>
            <dd className={alert ? 'danger-text' : undefined}>
              {h?.thermal ?? 'Unknown'}
            </dd>
            {(!h || (h.fanRPM?.length ?? 0) > 0) && (
              <small>
                Fan {h?.fanRPM?.map((n) => num(n)).join(' / ') ?? '—'} RPM
              </small>
            )}
          </div>
        </dl>
      )}
      <p className="footnote">
        {thermalBandLegend(unit)
          .map((b) => b.text)
          .join(' · ')}
        . Bands are for display, not Apple’s safety limits.
      </p>
      <StdRows foot>
        <FoldRow
          label="Hardware history"
          line="CPU, GPU and temperatures over time"
          open={expanded}
          onToggle={setExpanded}
        >
          {expanded && <HardwareHistory paused={paused} />}
        </FoldRow>
      </StdRows>
    </section>
  );
}
export function ProcessPanel({ h }: { h: Hardware | undefined }) {
  const [sort, setSort] = useState('gpu');
  const processes = useMemo(
    () =>
      [...(h?.processes ?? [])].sort((a, b) =>
        sort === 'gpu'
          ? (b.gpu ?? -1) - (a.gpu ?? -1)
          : sort === 'cpu'
            ? b.cpu - a.cpu
            : b.memoryGB - a.memoryGB,
      ),
    [h?.processes, sort],
  );
  return (
    <section className="panel process-panel">
      {/* Redesign pass 2: a plain title, no eyebrow or slogan. */}
      <div className="panel-heading">
        <div>
          <h2>Processes</h2>
        </div>
      </div>
      <div className="chart-toolbar">
        <Choice
          value={sort}
          onChange={setSort}
          label="Sort processes"
          options={[
            { value: 'gpu', label: 'GPU first' },
            { value: 'cpu', label: 'CPU first' },
            { value: 'memory', label: 'Memory first' },
          ]}
        />
      </div>
      <div className="process-scroll">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Process</TableHead>
              <TableHead className="numeric">CPU</TableHead>
              <TableHead className="numeric">GPU</TableHead>
              <TableHead className="numeric">Memory</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {processes.slice(0, 20).map((p) => (
              <TableRow key={p.pid}>
                <TableCell>
                  <span className="process-name">{p.name}</span>
                  <span className="pid">{p.pid}</span>
                </TableCell>
                <TableCell className="numeric">{num(p.cpu, 1)}%</TableCell>
                <TableCell className="numeric gpu-cell">
                  {p.gpu == null ? '—' : `${num(p.gpu, 1)}%`}
                </TableCell>
                <TableCell className="numeric">
                  {num(p.memoryGB, 2)} GB
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <p className="footnote">
        GPU is measured per process, refreshed each second. “—” means macOS
        exposes no GPU counter. CPU cores and GPU queues can overlap, so ratios
        may exceed 100%.
      </p>
    </section>
  );
}
/** A rate as every rate in the app reads (spec §6): "26¢/h", "4.2¢/h". */
function centsRate(usdPerHour: number | null | undefined) {
  if (usdPerHour == null || !Number.isFinite(usdPerHour)) return '—';
  return `${centsTick(usdPerHour)}/h`;
}
function centsTick(usd: number) {
  return `${usd < 0 ? '−' : ''}${centsText(Math.abs(usd * 100))}`;
}
/** Earnings detail › Chart (redesign pass 2, spec §4): the metric and period in the card's
 * header, the model filter, the chart stacked by model with its legend under it, then the By
 * model list. How it is counted folds in at the foot. */
export type EarningsView = { range: Range; metric: string; model: string };
export const DEFAULT_EARNINGS_VIEW: EarningsView = {
  range: { preset: '24h' },
  metric: 'usd',
  model: ALL_EARNINGS,
};

export const EarningsPanel = memo(function EarningsPanel({
  m,
  at,
  forecast,
  ledger,
  lifetimeJobs,
  view,
  onView,
}: {
  m: Monitor | undefined;
  at: number;
  forecast?: Forecast;
  /** The hourly ledger's start and Darkbloom's 1,000-job window (lib/history-start). */
  ledger?: RecordedHistory | null;
  /** Darkbloom's lifetime count of this account's earnings. */
  lifetimeJobs?: number | null;
  /** The chart's window, measure and model, kept by the parent so they survive a switch to
   * the Days or Credits tab (which unmounts this panel). Without them the panel keeps its own. */
  view?: EarningsView;
  onView?: (next: EarningsView) => void;
}) {
  const screenActive = useScreenActive();
  const [own, setOwn] = useState<EarningsView>(DEFAULT_EARNINGS_VIEW);
  const { range, metric, model } = view ?? own;
  const update = onView ?? setOwn;
  const setRange = (next: Range) => update({ range: next, metric, model });
  const setMetric = (next: string) => update({ range, metric: next, model });
  const setModel = (next: string) => update({ range, metric, model: next });
  const filtered = model !== ALL_EARNINGS;
  const canBreakDown = canBreakDownByModel(metric, model);
  const modelLabel = (name: string) =>
    name === UNATTRIBUTED ? 'Unattributed / adjustments' : shortModel(name);
  const b = bounds(range, at);
  // A new install's history starts at Darkbloom's newest 1,000 jobs: say so, not a short chart.
  const historyNote = historyStartNote({
    history: ledger,
    range: b,
    lifetimeJobs,
  });
  const modelOptions = useMemo(() => {
    const names = new Set(
      m?.hours.flatMap((h) => Object.keys(h.categories)) ?? [],
    );
    for (const name of forecast?.modelProjection?.models ?? []) names.add(name);
    if (
      m?.hours.some(
        (h) =>
          Math.round(h.usd * 1e6) !==
          Object.values(h.categories).reduce(
            (sum, usd) => sum + Math.round(usd * 1e6),
            0,
          ),
      )
    )
      names.add(UNATTRIBUTED);
    if (filtered) names.add(model);
    return [...names].sort();
  }, [m, forecast?.modelProjection?.models, filtered, model]);
  const selectedName = filtered ? modelLabel(model) : 'All earnings';
  const selectedColor = filtered ? modelColor(model) : 'var(--c-82efb5)';
  const hours = useMemo(
    () =>
      // Hour buckets that straddle the window's edge count for the part inside it.
      clipEarningsHours(
        earningsMetrics(
          filterEarningsHours(
            m?.hours.filter((h) => h.at + 3600 > b.start && h.at < b.end) ??
              [],
            model,
          ),
          m?.observedAt ?? m?.updatedAt ?? at,
          m?.coverageStartedAt,
          m?.coverageIntervals,
          (m?.gaps ?? 0) > (m?.coverageIntervals?.length ?? 0),
        ),
        b.start,
        b.end,
        m?.observedAt ?? m?.updatedAt ?? at,
      ),
    [m, b.start, b.end, at, model],
  );
  const total = hours.reduce(
    (a, h) => ({
      usd: a.usd + h.usd,
      jobs: a.jobs == null || h.jobs == null ? null : a.jobs + h.jobs,
      seconds: a.seconds + h.seconds,
      rateComplete: a.rateComplete && h.rateComplete,
    }),
    {
      usd: 0,
      jobs: 0 as number | null,
      seconds: 0,
      rateComplete: true,
    },
  );
  const rateSeconds = total.rateComplete ? total.seconds : 0;
  // The total adds up only what was recorded: with time missing it reads "at least". An amount
  // the lifetime total gives for a whole gap inside the period (no hour, no model) is added; never
  // to one model's total.
  const coverage = earningsCoverage(
    { start: b.start, end: Math.min(b.end, at) },
    m?.coverageIntervals,
    !filtered,
  );
  const partialTotal = !!m && coverage.partial;
  const recoveredTotal = !!m && metric !== 'perHour' && hasRecovered(coverage);
  const shownUsd = total.usd + (recoveredTotal ? coverage.recoveredUsd : 0);
  const cumulative = useMemo(
    () =>
      cumulativeEarnings(
        hours,
        m?.observedAt ?? m?.updatedAt ?? at,
        m?.coverageStartedAt,
      ),
    [hours, m?.observedAt, m?.updatedAt, m?.coverageStartedAt, at],
  );
  // At the Manager's number for the one model it projects, tagged with its source.
  const projected = filterModelProjection(forecast?.modelProjection, model);
  const projectedModel =
    projected?.models.length === 1 ? projected.models[0] : null;
  const expectedNow = useExpectedPay(projectedModel ? [projectedModel] : []);
  const expectedOne = projectedModel
    ? (expectedNow?.get(projectedModel) ?? null)
    : null;
  const modelProjection = projectionOnExpected(
    projected,
    expectedOne?.usdPerHour,
  );
  const perModel = useMemo(
    () =>
      modelEarnings(
        hours,
        m?.observedAt ?? m?.updatedAt ?? at,
        m?.coverageStartedAt,
      ),
    [hours, m?.observedAt, m?.updatedAt, m?.coverageStartedAt, at],
  );
  // One row per tracked hour: the combined rate, and each model's part of it.
  const hourlyRateChart = useMemo(
    () => hourlyRateRows(hours, perModel.series),
    [hours, perModel.series],
  );
  // Stacked by model whenever the chart can be (spec §4: no Combined choice). Per hour with
  // only base rewards or older combined totals in the window draws the combined rate instead.
  const perHourByModel =
    canBreakDown && metric === 'perHour'
      ? modelRateState(hourlyRateChart, perModel.series)
      : 'ready';
  const byModel = canBreakDown && perHourByModel !== 'noModels';
  // By model has nothing to draw without a model's rate: show why instead.
  const rateByModelState =
    byModel && metric === 'perHour' ? perHourByModel : 'ready';
  // Per hour, By model: the list leads with each model's average ¢/h (they add up to the
  // headline's period average).
  const rateCards = byModel && metric === 'perHour' && rateSeconds > 0;
  const projectionModels = modelProjection?.models ?? [];
  const projectionName = filtered
    ? selectedName
    : byModel
      ? projectionModels.map(shortModel).join(' + ') || 'current models'
      : 'combined total';
  const projectionColor = filtered
    ? selectedColor
    : byModel
      ? projectionModels.length === 1
        ? modelColor(projectionModels[0])
        : 'var(--c-dab7ff)'
      : 'var(--c-82efb5)';
  const projectionBaseline = useMemo(
    () =>
      byModel && modelProjection?.models.length
        ? cumulativeForModels(perModel, modelProjection.models, cumulative)
        : cumulative,
    [byModel, perModel, modelProjection?.models, cumulative],
  );
  // The stacked bars show all contributions. A matching solid serving-model
  // subtotal still anchors the dotted forecast exactly, including joint rates.
  const needsProjectionBaseline = byModel;
  const liveRange = b.start < at && (!range.end || range.end >= at);
  // The projection runs to the end of this hour (the horizon picker went in pass 2).
  const projectionEnd = range.end ?? forecast?.hourEnd ?? at;
  const cumulativeWithProjection = useMemo(
    () =>
      projectedCumulative(
        projectionBaseline,
        liveRange ? modelProjection : undefined,
        projectionEnd,
      ),
    [projectionBaseline, liveRange, modelProjection, projectionEnd],
  );
  const projectedEnd = cumulativeWithProjection.at(-1);
  const hasProjection = projectedEnd?.predicted != null;
  const projectionStart = cumulativeWithProjection.find(
    (point) => point.predicted != null,
  );
  const series = [...perModel.series].sort((a, b) => b.usd - a.usd);
  const periodShares = earningsShares(series.map((s) => s.usd));
  // Put the serving model(s) at the bottom so their solid forecast anchor also
  // follows the top of their own stack, never other models or base rewards.
  const barSeries =
    metric === 'cumulative' && hasProjection
      ? [...series].sort(
          (a, b) =>
            Number(projectionModels.includes(b.model)) -
            Number(projectionModels.includes(a.model)),
        )
      : series;
  const emptyModels = Object.fromEntries(series.map((s) => [s.key, null]));
  const cumulativeChart = cumulativeWithProjection.map((point, i) => ({
    ...point,
    byModel: perModel.cumulative[i]?.byModel ?? emptyModels,
  }));
  const labels: Record<string, string> = {
    usd: 'Tracked earnings',
    cumulative: 'Cumulative tracked earnings',
    perHour: 'Earnings per hour',
  };
  const showForecast =
    forecast &&
    forecast.hourEnd > b.start &&
    forecast.hourStart < b.end &&
    (!range.end || range.end >= forecast.at);
  // Hourly all-model forecasts include base rewards. A filtered hour instead
  // uses only the exactly matching serving-model projection and confirmed USD.
  let earningsForecast = forecast;
  if (filtered && forecast) {
    const actual = hours.find((h) => h.at === forecast.hourStart)?.usd ?? null;
    const projection = projectedEarningsHour(hours, modelProjection, {
      start: forecast.hourStart,
      end: forecast.hourEnd,
      at,
      observedAt: m?.observedAt ?? m?.updatedAt ?? at,
      sourceReady: forecast.earnings.status === 'ready',
    });
    earningsForecast = {
      ...forecast,
      earnings: {
        status: projection != null ? 'ready' : 'unavailable',
        actual,
        projected: projection ?? null,
        additional:
          projection != null && actual != null ? projection - actual : null,
        jobsProjected: null,
        detail: !modelProjection
          ? model === 'base_reward' || model === UNATTRIBUTED
            ? 'This category shows confirmed earnings only.'
            : 'This hour’s estimate is available only when this model is running on its own; joint-model estimates are not split.'
          : projection == null
            ? forecast.earnings.status !== 'ready'
              ? forecast.earnings.detail
              : modelProjection.status !== 'ready'
                ? modelProjection.detail
                : 'Waiting for a fresh, recorded current hour to anchor this model’s estimate.'
            : modelProjection.detail,
      },
    };
  }
  const chartHours = withHourProjection(
    hours,
    earningsForecast,
    !!showForecast,
  );
  const hourlyChart = chartHours.map((h) => ({
    ...h,
    byModel:
      perModel.hourly.find((point) => point.at === h.at)?.byModel ??
      emptyModels,
  }));
  const plottedRows =
    metric === 'cumulative'
      ? cumulativeChart
      : metric === 'perHour'
        ? hourlyRateChart
        : hourlyChart;
  // Bars retain real elapsed time when hours are missing. Half-hour padding
  // keeps the first/last bucket fully visible without inventing zero samples.
  // Earnings per hour is a line, except By model, which stacks hourly bars.
  const hourlyBars =
    metric !== 'cumulative' && (metric !== 'perHour' || byModel);
  const firstAt = plottedRows[0]?.at ?? at;
  const lastAt = plottedRows.at(-1)?.at ?? at;
  const edgePadding = hourlyBars || firstAt === lastAt ? 1800 : 0;
  const chartDomain: [number, number] = [
    firstAt - edgePadding,
    lastAt + edgePadding,
  ];
  const chartSpan = chartDomain[1] - chartDomain[0];
  const axisMaximum = plottedRows.reduce((maximum, row) => {
    const point = row as unknown as Record<string, unknown>;
    const amounts = byModel
      ? Object.values((point.byModel ?? {}) as Record<string, unknown>)
      : [point[metric]];
    if (metric === 'usd') amounts.push(point.projected);
    const finite = amounts.filter(
      (value): value is number =>
        typeof value === 'number' && Number.isFinite(value),
    );
    const positive = finite.reduce((sum, value) => sum + Math.max(0, value), 0);
    const negative = finite.reduce((sum, value) => sum + Math.min(0, value), 0);
    const predicted =
      typeof point.predicted === 'number' && Number.isFinite(point.predicted)
        ? Math.abs(point.predicted)
        : 0;
    return Math.max(maximum, positive, Math.abs(negative), predicted);
  }, 0);
  const axisPrecision = currencyAxisPrecision(axisMaximum);
  // Per hour reads in ¢/h like every rate; the totals stay in $.
  const axisTick = (v: number) =>
    metric === 'perHour' ? centsTick(v) : money(v, axisPrecision);
  const projectedBy = hasProjection
    ? new Date(projectedEnd.at * 1000).toLocaleString([], {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      })
    : '';
  return (
    <section className="panel std-card earnings-panel earnings-detail">
      <header className="earnings-detail-head">
        <h2 className="std-card-title">
          Earnings
          <InfoTip label="About this chart" className="align-start">
            Your confirmed credits, saved on this Mac by the hour. Base rewards
            are included and shown apart.
          </InfoTip>
        </h2>
        <div className="earnings-detail-pickers">
          <Choice
            label="Earnings chart metric"
            value={metric}
            onChange={setMetric}
            options={[
              { value: 'usd', label: 'Earnings' },
              { value: 'cumulative', label: 'Cumulative' },
              { value: 'perHour', label: 'Per hour' },
            ]}
          />
          <RangePicker
            value={range}
            onChange={setRange}
            label="Earnings range"
            presets={EARNINGS_RANGES}
          />
        </div>
      </header>
      <div className="earnings-detail-filter">
        <Choice
          label="Filter earnings by model"
          value={model}
          onChange={setModel}
          options={[
            { value: ALL_EARNINGS, label: 'All models + rewards' },
            ...modelOptions.map((name) => ({
              value: name,
              label:
                name === UNATTRIBUTED || name === 'base_reward'
                  ? modelLabel(name)
                  : name,
            })),
          ]}
        />
      </div>
      <div className="chart-summary">
        <strong>
          {metric === 'perHour'
            ? centsRate(periodRate(total.usd, rateSeconds))
            : m
              ? `${partialTotal ? '≥ ' : ''}${money(shownUsd)}${partialTotal ? '*' : ''}`
              : '—'}
        </strong>
        <span>
          {metric === 'perHour' ? 'Period average · ' : ''}
          {/* The ledger is the account's hourly totals: every Mac on it, not just this one
              (Overview's Today and Days are this Mac's). */}
          {selectedName} · all Macs ·{' '}
          {/* Before the first snapshot there is no ledger yet: never a zero. */}
          {!m
            ? 'Loading earnings…'
            : total.jobs == null
              ? 'Job count unavailable'
              : `${partialTotal || recoveredTotal ? '≥ ' : ''}${num(total.jobs)} jobs`}
          {partialTotal && metric !== 'perHour' && (
            <span title={PARTIAL_TOTAL_DETAIL}>
              {' '}
              · * {partialTotalNote(coverage.missingSeconds, 'this period')}
            </span>
          )}
          {recoveredTotal && (
            <span title={RECOVERED_TOTAL_DETAIL}>
              {' '}
              ·{' '}
              {recoveredTotalNote(
                money(coverage.recoveredUsd),
                coverage.recoveredSeconds,
              )}
            </span>
          )}
        </span>
      </div>
      <div className="earnings-chart">
        {!screenActive ? null : (
            metric === 'cumulative'
              ? cumulative.length
              : metric === 'perHour'
                ? hourlyRateChart.length && rateByModelState === 'ready'
                : chartHours.length
          ) ? (
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 600, height: 206 }}
          >
            <ComposedChart<{ at: number }>
              key={`${JSON.stringify(range)}:${metric}:${model}`}
              stackOffset="sign"
              data={plottedRows}
              margin={{
                top: metric === 'cumulative' && hasProjection ? 28 : 15,
                right: 16,
                // The y-axis labels start at the card's padding, as the title does (pass 3,
                // mac P3): no negative margin, and the axis as wide as its longest label.
                left: 0,
                bottom: 0,
              }}
            >
              <CartesianGrid
                stroke="var(--c-27303c)"
                vertical={false}
                strokeDasharray="2 6"
              />
              <XAxis
                dataKey="at"
                type="number"
                domain={chartDomain}
                allowDataOverflow
                tickFormatter={(v) =>
                  b.end - b.start < 86401
                    ? new Date(v * 1000).toLocaleTimeString([], {
                        hour: '2-digit',
                        minute: '2-digit',
                      })
                    : new Date(v * 1000).toLocaleDateString([], {
                        month: 'short',
                        day: 'numeric',
                      })
                }
                minTickGap={70}
                tick={{ fill: 'var(--c-8997aa)', fontSize: 12 }}
                axisLine={false}
                tickLine={false}
              />
              {metric === 'cumulative' && hasProjection && projectionStart && (
                <>
                  <ReferenceArea
                    x1={projectionStart.at}
                    x2={projectedEnd.at}
                    fill={projectionColor}
                    fillOpacity={0.07}
                    strokeOpacity={0}
                  />
                  <ReferenceLine
                    x={projectionStart.at}
                    stroke="var(--c-b4a5c8)"
                    strokeDasharray="3 5"
                    label={{
                      value: 'Now',
                      position: 'insideTopLeft',
                      fill: 'var(--c-d8cce7)',
                      fontSize: 12,
                    }}
                  />
                </>
              )}
              <YAxis
                tickFormatter={axisTick}
                width={Math.ceil(axisTick(axisMaximum).length * 6.6) + 8}
                tick={{ fill: 'var(--c-8997aa)', fontSize: 12 }}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip
                contentStyle={{
                  background: 'var(--c-171d27)',
                  border: '1px solid var(--c-354153)',
                  borderRadius: 10,
                }}
                labelFormatter={(v, payload) => {
                  if (metric !== 'usd')
                    return new Date(Number(v) * 1000).toLocaleString();
                  // Hourly dollar bars: the hour's total follows the time.
                  const time = new Date(Number(v) * 1000).toLocaleString([], {
                    year: 'numeric',
                    month: 'numeric',
                    day: 'numeric',
                    hour: 'numeric',
                    minute: '2-digit',
                  });
                  return hourTooltipTitle(
                    time,
                    payload?.[0]?.payload,
                    at,
                    money,
                  );
                }}
                formatter={(v, name, item) => {
                  const key = String(item.dataKey ?? '');
                  const amounts = series.map(
                    (s) => item.payload?.byModel?.[s.key] ?? 0,
                  );
                  const shares = byModel ? earningsShares(amounts) : null;
                  const index = series.findIndex(
                    (s) => key === `byModel.${s.key}`,
                  );
                  const share = shares && index >= 0 ? shares[index] : null;
                  return [
                    `${metric === 'perHour' ? centsRate(Number(v)) : money(Number(v))}${share != null ? ` · ${num(share, 1)}% of ${metric === 'cumulative' ? 'total so far' : 'hour total'}` : ''}`,
                    name === 'projected'
                      ? 'Estimated remaining earnings'
                      : name === 'predicted'
                        ? `Projected ${projectionName}`
                        : name === 'cumulative'
                          ? `Confirmed ${projectionName}`
                          : byModel
                            ? name
                            : `${filtered ? selectedName + ' · ' : ''}${labels[metric]}`,
                  ];
                }}
              />
              {byModel ? (
                barSeries.map((s) => (
                  <Bar
                    key={s.model}
                    dataKey={`byModel.${s.key}`}
                    name={modelLabel(s.model)}
                    stackId="earnings"
                    fill={s.color}
                    maxBarSize={24}
                    shape={<TimeBucketBar spanSeconds={chartSpan} />}
                    activeBar={false}
                    isAnimationActive={false}
                  />
                ))
              ) : metric === 'cumulative' ? (
                <Area
                  type="stepAfter"
                  dataKey="cumulative"
                  stroke={selectedColor}
                  strokeWidth={2}
                  fill={selectedColor}
                  fillOpacity={0.12}
                  connectNulls={false}
                  dot={false}
                  isAnimationActive={false}
                />
              ) : metric === 'perHour' ? (
                <Line
                  type="linear"
                  dataKey="perHour"
                  stroke={selectedColor}
                  strokeWidth={2}
                  connectNulls={false}
                  dot={{ r: 2, strokeWidth: 0, fill: selectedColor }}
                  activeDot={{ r: 5 }}
                  isAnimationActive={false}
                />
              ) : (
                <Bar
                  dataKey={metric}
                  stackId="earnings"
                  fill={selectedColor}
                  radius={[3, 3, 0, 0]}
                  maxBarSize={24}
                  shape={<TimeBucketBar spanSeconds={chartSpan} />}
                  isAnimationActive={false}
                />
              )}
              {metric === 'cumulative' &&
                needsProjectionBaseline &&
                hasProjection && (
                  <Line
                    type="stepAfter"
                    dataKey="cumulative"
                    stroke={projectionColor}
                    strokeWidth={2.5}
                    strokeOpacity={0.85}
                    connectNulls={false}
                    dot={false}
                    isAnimationActive={false}
                  />
                )}
              {metric === 'cumulative' && hasProjection && (
                <Line
                  type="linear"
                  dataKey="predicted"
                  stroke={projectionColor}
                  strokeWidth={3.5}
                  strokeDasharray="1 7"
                  strokeLinecap="round"
                  connectNulls={false}
                  dot={false}
                  activeDot={{
                    r: 6,
                    stroke: 'var(--c-10151c)',
                    strokeWidth: 2,
                  }}
                  isAnimationActive={false}
                />
              )}
              {metric === 'cumulative' && hasProjection && projectionStart && (
                <>
                  <ReferenceDot
                    x={projectionStart.at}
                    y={projectionStart.predicted!}
                    r={4.5}
                    fill={projectionColor}
                    stroke="var(--c-10151c)"
                    strokeWidth={2}
                  />
                  <ReferenceDot
                    x={projectedEnd.at}
                    y={projectedEnd.predicted!}
                    r={6}
                    fill="var(--c-171520)"
                    stroke={projectionColor}
                    strokeWidth={2.5}
                  />
                </>
              )}
              {metric === 'usd' && (
                <Bar
                  dataKey="projected"
                  stackId="earnings"
                  fill={selectedColor}
                  fillOpacity={0.22}
                  stroke={selectedColor}
                  strokeOpacity={0.45}
                  strokeDasharray="3 3"
                  radius={[3, 3, 0, 0]}
                  maxBarSize={24}
                  shape={<TimeBucketBar spanSeconds={chartSpan} />}
                  isAnimationActive={false}
                />
              )}
            </ComposedChart>
          </ResponsiveContainer>
        ) : (
          <div className="empty">
            {!m
              ? 'Loading earnings…'
              : metric === 'perHour' && hourlyRateChart.length
                ? 'No per-model rate in this window: its hours have no tracked time or a coverage gap. Confirmed amounts are listed below.'
                : 'No tracked earnings in this window.'}
          </div>
        )}
      </div>
      <HistoryStartNote note={historyNote} />
      {/* The legend, under the chart (spec §4). */}
      {metric === 'cumulative' ? (
        <div className="projection-legend">
          <span>
            <i />
            {byModel ? 'Confirmed · by model' : 'Confirmed earnings'}
          </span>
          {needsProjectionBaseline && hasProjection && (
            <span>
              <i
                className="confirmed-total"
                style={{ background: projectionColor }}
              />
              Confirmed {projectionName}
            </span>
          )}
          {hasProjection && (
            <span style={{ color: projectionColor }}>
              <i
                className="model-dotted"
                style={{ borderColor: projectionColor }}
              />
              Projected {projectionName}
            </span>
          )}
        </div>
      ) : (
        <div className="projection-legend">
          {byModel ? (
            series.map((s) => (
              <span key={s.model}>
                <i style={{ background: s.color }} />
                {modelLabel(s.model)}
              </span>
            ))
          ) : (
            <span>
              <i style={{ background: selectedColor }} />
              {metric === 'perHour' ? 'Earned per hour' : 'Earned'}
            </span>
          )}
          {metric === 'usd' &&
            showForecast &&
            earningsForecast?.earnings.status === 'ready' && (
              <span>
                <i className="faint" />
                Estimated rest of this hour
              </span>
            )}
        </div>
      )}
      {/* Cumulative: where the dotted line ends, the one estimate on this card. */}
      {metric === 'cumulative' && (
        <p className="earnings-detail-projection">
          {hasProjection ? (
            <>
              Projected {projectionName}:{' '}
              <strong>≈{money(projectedEnd.predicted)}</strong> by {projectedBy}
            </>
          ) : !liveRange ? (
            'A past period shows confirmed earnings only.'
          ) : filtered && !modelProjection ? (
            (earningsForecast?.earnings.detail ??
            'No projection for this selection.')
          ) : modelProjection?.status !== 'ready' ? (
            (modelProjection?.detail ?? 'Waiting for model earnings history.')
          ) : (
            'Waiting for a fresh recorded hour to anchor the projection.'
          )}
        </p>
      )}
      {series.length > 0 && (
        <h3 className="model-period-caption">
          {rateCards
            ? 'By model · average per hour'
            : recoveredTotal
              ? 'By model · share of what was recorded'
              : 'By model · share of the period'}
        </h3>
      )}
      <div className={`earnings-breakdown${byModel ? ' with-shares' : ''}`}>
        {series.map((s, index) => (
          <div key={s.model}>
            <span>
              <i style={{ background: s.color }} />
              {modelLabel(s.model)}
            </span>
            <strong>
              {rateCards
                ? centsRate(periodRate(s.usd, rateSeconds))
                : money(s.usd)}
            </strong>
            <small className="model-contribution">
              {rateCards ? `${money(s.usd)} earned · ` : ''}
              {periodShares
                ? `${num(periodShares[index], 1)}% of ${recoveredTotal ? 'recorded' : 'period'} earnings`
                : series.some((s) => s.usd < 0)
                  ? 'Share unavailable with negative adjustments'
                  : 'No earnings in this period'}
              {hasProjection && modelProjection?.models.includes(s.model)
                ? ' · in projection'
                : ''}
            </small>
            {byModel && periodShares && (
              <div className="model-share-track" aria-hidden="true">
                <div
                  style={{
                    width: `${periodShares[index]}%`,
                    background: s.color,
                  }}
                />
              </div>
            )}
          </div>
        ))}
      </div>
      {!total.rateComplete && (
        <p className="footnote">
          <span className="pulse-gap-marker" title={GAP_SENTENCE}>
            gap · rate unavailable
          </span>
        </p>
      )}
      {/* The chart's explanations, folded at the foot (spec §3: one ⓘ, two short sentences). */}
      <StdRows foot>
        <FoldRow label="How it’s counted">
          {byModel && rateByModelState === 'ready' && (
            <p>Base rewards stay separate.</p>
          )}
          {m?.liveCredits && (
            <p>
              {m.liveCredits.status === 'synced'
                ? 'Live confirmed credits are included between Monitor updates.'
                : m.liveCredits.status === 'partial'
                  ? 'Known new credits are included; tracking coverage has not fully caught up.'
                  : m.liveCredits.status === 'stale'
                    ? 'Showing saved confirmed credits while earnings reconnect.'
                    : m.liveCredits.detail}{' '}
              The same ledger updates every earnings view.
            </p>
          )}
          {!total.rateComplete && <p>{GAP_SENTENCE}</p>}
          {partialTotal && <p>{PARTIAL_TOTAL_DETAIL}</p>}
          {recoveredTotal && <p>{RECOVERED_TOTAL_DETAIL}</p>}
          {metric === 'perHour' && (
            <p>
              {filtered
                ? 'Selected earnings per tracked time, including periods when other models ran.'
                : byModel
                  ? 'Each model’s ¢/h is what it earned in the hour over the hour’s full tracked time, including time when other models ran; a mid-hour switch splits the bar by what each model earned. The models and base rewards add up to the combined rate. An hour where a model recorded nothing is left blank.'
                  : 'Rates include base rewards.'}{' '}
              Partial hours use observed time; gaps mark missing records.
            </p>
          )}
          {metric === 'cumulative' && (
            <>
              {byModel && rateByModelState === 'ready' && hasProjection && (
                <p className="model-chart-caption">
                  The solid {projectionName} line joins its dotted projection at
                  the same confirmed amount.
                </p>
              )}
              {hasProjection && (
                <p className="forecast-explanation">
                  Estimated inference earnings: ≈
                  {centsRate(modelProjection?.ratePerHour)}
                  {expectedOne && (
                    <>
                      {' '}
                      <SourceTag
                        source={expectedOne}
                        title={`${modelProjection?.models.map(shortModel).join(' + ')} · ≈${centsRate(modelProjection?.ratePerHour)}`}
                      />
                    </>
                  )}
                  .{' '}
                  {modelProjection?.models.map(shortModel).join(' + ')} ·{' '}
                  {expectedOne ? (
                    'the Manager’s estimate for the next hour. '
                  ) : (
                    <>
                      {num(modelProjection?.hours, 1)} observed hours across{' '}
                      {plural(modelProjection?.days, 'day')}.{' '}
                      {modelProjection?.detail}{' '}
                    </>
                  )}
                  Assumes these models stay online.
                  This is an estimate, not a guaranteed payout.
                  {range.end && range.end > at + 86400
                    ? ' Projection is limited to the next 24 hours.'
                    : ''}
                </p>
              )}
              <p className="cumulative-note">
                {filtered && (model === 'base_reward' || model === UNATTRIBUTED)
                  ? 'This category shows confirmed earnings only.'
                  : filtered
                    ? 'The projection starts at this model’s confirmed earnings. Base rewards and other models are excluded.'
                    : byModel
                      ? 'The projection starts at the serving models’ confirmed earnings; other models and base rewards stay separate.'
                      : 'The projection starts at the confirmed combined total, including base rewards.'}{' '}
                Future estimates add inference earnings only. Gaps mark missing
                hourly records.
              </p>
            </>
          )}
          <p>
            Hourly source: includes the entire boundary hours. Rates use
            observed time within those hours. History begins{' '}
            {m?.coverageStartedAt
              ? new Date(m.coverageStartedAt * 1000).toLocaleString()
              : 'when available'}
            .{' '}
            {m?.gaps
              ? `${m.gaps} coverage gaps may reduce tracked totals.`
              : ''}
            {filtered
              ? ' Only this selection is included in the chart and summary. Older missing category job counts remain unavailable; unlabeled earnings stay in Unattributed / adjustments.'
              : ''}
            {m?.status === 'stale' ? ' History is stale.' : ''}
          </p>
        </FoldRow>
      </StdRows>
    </section>
  );
});
type Credits = CreditHistory;
export const CreditsPanel = memo(function CreditsPanel({
  paused,
  revision = 0,
}: {
  paused: boolean;
  revision?: number;
}) {
  const [preferences, setPreferences] = useState(() => {
    try {
      return readCreditPreferences(localStorage.getItem(creditPreferencesKey));
    } catch {
      return readCreditPreferences(null);
    }
  });
  // Earnings detail › Credits is the list (redesign pass 2): the Model leaderboard went, and a
  // saved leaderboard choice reads as the list.
  const { sort, category, limit, showSummary } = preferences;
  const [model, setModel] = useState('');
  const [page, setPage] = useState(1),
    [range, setRange] = useState<Range>({ preset: 'all' });
  useEffect(() => {
    try {
      localStorage.setItem(creditPreferencesKey, JSON.stringify(preferences));
    } catch {
      /* Optional view preferences. */
    }
  }, [preferences]);
  const [browseWindow, setBrowseWindow] = useState<{
    start: number;
    end: number;
  } | null>(null);
  const queryKey = JSON.stringify([
    page,
    limit,
    range,
    browseWindow,
    sort,
    category,
    model,
  ]);
  const [saved, setSaved] = useState<{
    key: string;
    data: Credits | null;
    error: string;
    window?: { start: number; end: number };
  } | null>(null);
  const data = saved?.key === queryKey ? saved.data : null;
  const error = saved?.key === queryKey ? saved.error : '';
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  const revisionRef = useRef(revision);
  revisionRef.current = revision;
  useEffect(() => {
    if (!active || !pageVisible || (paused && data)) return;
    let latest: Credits | null = null;
    let loadedWindow: { start: number; end: number } | undefined;
    let loadedRevision: number | undefined;
    let refreshedAt = 0;
    return startChartPolling({
      load: async (signal) => {
        const requestedRevision = revisionRef.current;
        // Revisions can arrive every second. Do not abort an in-flight phone
        // request for each one: finish it, then immediately catch up as needed.
        if (
          latest &&
          loadedRevision === requestedRevision &&
          Date.now() - refreshedAt < 15000
        )
          return latest;
        const b = browseWindow ?? bounds(range);
        const response = await fetch(
          `/api/credits?from=${b.start}&to=${b.end}&page=${page}&limit=${limit}&sort=${encodeURIComponent(sort)}&category=${encodeURIComponent(category)}&model=${encodeURIComponent(model)}`,
          { signal, cache: 'no-store' },
        );
        if (!response.ok) throw Error('Credit history is unavailable.');
        const value = (await response.json()) as Credits;
        if (
          !validCreditHistory(value) ||
          value.page !== page ||
          value.limit !== Number(limit)
        )
          throw Error('Credit history returned an incomplete response.');
        latest = value;
        loadedWindow = b;
        loadedRevision = requestedRevision;
        refreshedAt = Date.now();
        return value;
      },
      onValue: (value) => {
        const lastPage = Math.max(1, Math.ceil(value.count / Number(limit)));
        if (page > lastPage) {
          setPage(lastPage);
          if (lastPage === 1) setBrowseWindow(null);
          return;
        }
        setSaved((previous) =>
          previous?.key === queryKey &&
          previous.data === value &&
          !previous.error
            ? previous
            : { key: queryKey, data: value, error: '', window: loadedWindow },
        );
      },
      onError: (error) =>
        setSaved((previous) => ({
          key: queryKey,
          data: previous?.key === queryKey ? previous.data : null,
          window: previous?.key === queryKey ? previous.window : undefined,
          error: error.message,
        })),
      intervalMs: 1000,
      repeat: !paused,
    });
    // The saved result freezes this query when paused. Revision updates are
    // read by the serial poller, never used to restart an active request.
  }, [queryKey, paused, active, pageVisible]);
  const pages = Math.max(1, Math.ceil((data?.count ?? 0) / Number(limit)));
  const previousDisabled = !data || page <= 1;
  const nextDisabled = !data || page >= pages;
  function resetPage() {
    setPage(1);
    setBrowseWindow(null);
  }
  return (
    <section className="panel std-card credits-panel">
      <h2 className="std-card-title">Credit history</h2>
      <div className="chart-toolbar">
        <Choice
          label="Credit sort order"
          value={sort}
          options={creditSortOptions}
          onChange={(sort) => {
            resetPage();
            setPreferences((p) => ({ ...p, sort }));
          }}
        />
        <Choice
          label="Credit category"
          value={category}
          options={[
            { value: 'all', label: 'All credits' },
            { value: 'inference', label: 'Inference only' },
            { value: 'base_reward', label: 'Base rewards' },
          ]}
          onChange={(category) => {
            resetPage();
            setModel('');
            setPreferences((p) => ({ ...p, category }));
          }}
        />
        <Choice
          label="Credit model"
          value={model}
          options={[
            { value: '', label: 'All model labels' },
            ...[
              ...new Set([...(data?.models ?? []), ...(model ? [model] : [])]),
            ].map((value) => ({
              value,
              label: shortModel(value) || 'Unattributed',
            })),
          ]}
          onChange={(model) => {
            resetPage();
            setModel(model);
          }}
        />
        <Choice
          label="Credits per page"
          value={limit}
          onChange={(v) => {
            setPage(1);
            setBrowseWindow(null);
            setPreferences((p) => ({ ...p, limit: v }));
          }}
          options={['25', '100', '250'].map((v) => ({
            value: v,
            label: `${v} per page`,
          }))}
        />
        <RangePicker
          value={range}
          onChange={(r) => {
            setPage(1);
            setBrowseWindow(null);
            setRange(r);
          }}
          label="Credit history range"
        />
      </div>
      <p className="small muted">
        {num(data?.count)} saved credits ·{' '}
        {creditSortOptions.find((o) => o.value === sort)?.label.toLowerCase()} ·
        account-level history
      </p>
      {/* The selection's summary, folded (one fold style); open or closed is remembered. */}
      <StdRows>
        <FoldRow
          className="credit-summary-fold"
          label="Summary"
          line="Totals for this selection"
          open={showSummary}
          onToggle={(open) =>
            setPreferences((p) =>
              p.showSummary === open ? p : { ...p, showSummary: open },
            )
          }
        >
          {showSummary && data && (
            <div
              className="credit-summary"
              aria-label="Credit statistics for selected range"
            >
              <div>
                <span>Inference credits</span>
                <strong>{money(data.summary.inferenceUsd)}</strong>
                <small>
                  {num(data.count)} credits in this selection
                  {data.summary.tinyCount
                    ? `, ${num(data.summary.tinyCount)} of them paid $0.000002 or less`
                    : ''}
                </small>
              </div>
              <div>
                <span>Base rewards</span>
                <strong>{money(data.summary.baseRewardUsd)}</strong>
                <small>Kept separate from model earnings</small>
              </div>
              <div>
                <span>Average credit</span>
                <strong>{money(data.summary.averageUsd)}</strong>
                <small>Across the full filtered range</small>
              </div>
              <div>
                <span>Largest credit</span>
                <strong>{money(data.summary.maxUsd)}</strong>
                <small>
                  {num(data.summary.outputTokens)} reported output tokens in
                  range
                </small>
              </div>
            </div>
          )}
        </FoldRow>
      </StdRows>
      <p className="footnote">
        {browseWindow
          ? `Browsing credits through ${new Date(browseWindow.end * 1000).toLocaleString()}. Return to page 1 for the latest arrivals.`
          : paused
            ? 'View paused. Choose another page or range to load it once.'
            : range.end
              ? 'Selected dates · refreshing saved credits.'
              : 'Live · new arrivals update this page.'}
      </p>
      {error && (
        <p role="alert" className="notice">
          {error} {data ? 'Showing the last loaded credits for this page.' : ''}{' '}
          {paused
            ? 'Resume the live view to retry.'
            : 'Retrying automatically.'}
        </p>
      )}
      <div className="credits credits-scroll" aria-busy={!data && !error}>
        {data?.entries.map((entry) => (
          <div className="credit-row" key={entry.id}>
            <div>
              <strong>
                {entry.model ? shortModel(entry.model) : 'Unattributed'}
              </strong>
              <span>
                {new Date(entry.at).toLocaleString([], {
                  month: 'short',
                  day: 'numeric',
                  hour: '2-digit',
                  minute: '2-digit',
                  second: '2-digit',
                })}{' '}
                ·{' '}
                {entry.outputTokens === null
                  ? 'Output tokens not reported'
                  : `${num(entry.outputTokens)} output tokens`}
              </span>
            </div>
            <strong>{money(entry.usd)}</strong>
          </div>
        ))}
        {!data?.entries.length && (
          <div className="empty">
            {data
              ? 'No saved credits in this range.'
              : error
                ? 'Credits could not be loaded.'
                : 'Loading credits…'}
          </div>
        )}
      </div>
      <Pagination aria-label="Credit history pages">
        <PaginationContent>
          <PaginationItem>
            <PaginationPrevious
              href="#"
              aria-disabled={previousDisabled}
              tabIndex={previousDisabled ? -1 : 0}
              onClick={(e) => {
                e.preventDefault();
                if (!previousDisabled) {
                  setPage(page - 1);
                  if (page === 2) setBrowseWindow(null);
                }
              }}
            />
          </PaginationItem>
          <PaginationItem>
            <span className="page-number">
              {page} / {data ? pages : '…'}
            </span>
          </PaginationItem>
          <PaginationItem>
            <PaginationNext
              href="#"
              aria-disabled={nextDisabled}
              tabIndex={nextDisabled ? -1 : 0}
              onClick={(e) => {
                e.preventDefault();
                if (!nextDisabled) {
                  // Reuse the window that produced page 1, not the later click
                  // time, so new arrivals cannot move its last row onto page 2.
                  if (page === 1)
                    setBrowseWindow(saved?.window ?? bounds(range));
                  setPage(page + 1);
                }
              }}
            />
          </PaginationItem>
        </PaginationContent>
      </Pagination>
      <p className="footnote">
        The API supplies the latest 1,000 credits; new credits are saved
        locally. Available since{' '}
        {data?.coverageStart
          ? new Date(data.coverageStart * 1000).toLocaleString()
          : 'the first successful sync'}
        . Older hourly totals remain in Earnings.
      </p>
    </section>
  );
});
