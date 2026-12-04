'use client';
import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { readStatusJSON } from '@/lib/connection-status';
import { modelColor, modelDash } from '@/lib/model-earnings';
import { bandText, rankOnExpected } from '@/lib/expected-pay';
import type { Expected } from '@/lib/expected-pay';
import { distinctLabels } from '@/lib/model-label';
import { loadText } from '@/lib/analysis-compare';
import { centsText, payEstimator, toLoad, toPay } from '@/lib/model-pay';
import { usualRange } from '@/lib/usual-range';
import {
  NOW_AVERAGE,
  SCORE_AVERAGES,
  SCORE_WINDOWS,
  SMOOTH_SECONDS,
  defaultShown,
  hasScore,
  pointWords,
  rankModels,
  readScores,
  readingsStart,
  scorePlan,
  scoresAt,
  scoreRange,
  smoothSeries,
  EXPECTED_WINDOWS,
  expectedWindow,
  windowHours,
  windowSmooth,
  windowWords,
  type ScoreAverage,
  type ScoreReport,
  type ScoreWindow,
} from '@/lib/model-scores';
import { readZonesView } from '@/lib/pay-zones';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { Swatch } from './analysis-compare';
import { InfoTip } from './info-tip';
import { useExpectedPayRead } from './use-expected-pay';
import { SourceTag } from './source-tag';
import { useHourlyLoads } from './use-hourly-loads';
import './model-scores.css';

const BEN_URL = 'https://darkbloom.benbuschmann.com/';
// The scores are averages: a day's reading is looked at every minute (the Mac saves one a
// minute), a longer one (3, 7 or 30 days: a bigger read for the Mac) only once the viewer asks for
// it, and then every ten. A miss is tried again in ten seconds (doubling up to that look), so one
// failed first read does not leave the block on "Loading…" for minutes.
const DAY_REFRESH_MS = 60000;
const ZONES_REFRESH_MS = 120000;
const LONG_REFRESH_MS = 600000;
const RETRY_MS = 10000;
const TIMEOUT_MS = 45000;
const ZONES_TIMEOUT_MS = 25000;

/** The saved scores for the last `hours` (GET /api/opportunities?view=scores, the Mac's light
 * answer: the history and the latest reading, none of the study around it), read while `enabled`.
 * A report is kept with the hours it was read for, so picking another window shows Loading, not
 * the old window drawn over the new one. */
function useScores(
  enabled: boolean,
  paused: boolean,
  hours: number,
  intervalMs: number,
  lead: number,
) {
  const [read, setRead] = useState<{
    hours: number;
    report: ScoreReport;
  } | null>(null);
  const [error, setError] = useState('');
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const { from, to } = scoreRange(hours, Date.now() / 1000, lead);
        const res = await fetch(
          `/api/opportunities?view=scores&from=${from}&to=${to}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('Model scores could not be loaded. Retrying.');
        const value = readScores(await res.json());
        if (!value) throw Error('Model scores came back incomplete. Retrying.');
        return value;
      },
      onValue: (value) => {
        setRead({ hours, report: value });
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs,
      timeoutMs: TIMEOUT_MS,
      retryMs: RETRY_MS,
      repeat: !paused,
    });
  }, [enabled, active, pageVisible, paused, hours, intervalMs, lead]);
  return { report: read?.hours === hours ? read.report : null, error };
}

/** The pay behind the scores: the curves "Load now, by model" is built from
 * (GET /api/optimizer?view=zones), read while `enabled`. */
function useZones(enabled: boolean, paused: boolean) {
  const [view, setView] = useState<ReturnType<typeof readZonesView> | null>(
    null,
  );
  const [error, setError] = useState('');
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const now = Math.floor(Date.now() / 1000);
        return readZonesView(
          await sharedGet(
            `/api/optimizer?view=zones&from=${now - 3600}&to=${now}`,
            50000,
            signal,
            (r) => readStatusJSON(r, 'Numbers'),
            ZONES_TIMEOUT_MS,
          ),
        );
      },
      onValue: (value) => {
        setView(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: ZONES_REFRESH_MS,
      timeoutMs: ZONES_TIMEOUT_MS + 5000,
      retryMs: RETRY_MS,
      repeat: !paused,
    });
  }, [enabled, active, pageVisible, paused]);
  return { view, error };
}

/** A model's line look on ScoresChart: its own colour and dash, the same on every screen
 * (Andrew, Oct 20). Null: not on the chart. */
function seriesLook(ids: readonly string[], id: string) {
  return ids.includes(id)
    ? { color: modelColor(id), dash: modelDash(id) }
    : null;
}

/** One line per model shown, over the last day, 3 days, week or 30 days. Drawn on the Overview,
 * Analysis and Control; the window picker sits right under the plot (`under`, Andrew Oct 22). */
export function ScoresChart({
  report,
  ids,
  hours,
  smooth,
  label,
  unit = 'cents',
  live,
  under,
  sources,
}: {
  report: ScoreReport;
  ids: readonly string[];
  hours: number;
  smooth: number;
  label: (id: string) => string;
  /** What each line is: estimated pay in cents an hour, or the model's load. */
  unit?: 'cents' | 'load';
  /** Each model's figure right now, in the same unit: a ring at the right edge, and a line under
   * the chart (the line is an average and runs behind). */
  live?: ReadonlyMap<string, number>;
  /** Drawn right under the plot, above the readout: the window picker. */
  under?: ReactNode;
  /** Each model's expected pay now, for its source tag beside the Now reading (Andrew, Oct 29:
   * every model-earnings estimate shows its tag). */
  sources?: ReadonlyMap<string, Expected>;
}) {
  const valueText = (v: number) =>
    unit === 'load' ? loadText(v) : `${centsText(v)}/h`;
  const series = useMemo(
    () =>
      ids.map((id) => ({
        id,
        points: smoothSeries(report.history, id, smooth),
      })),
    [report, ids, smooth],
  );
  const plan = useMemo(
    () => scorePlan(series, hours, report.at, live),
    [series, hours, report.at, live],
  );
  // The pointed-at spot, 0 to 1 across; null: nothing pointed at. SVG titles never show in
  // the app's web view (Andrew, Oct 18: nothing on hover), so a readout sits under the chart.
  const [at, setAt] = useState<number | null>(null);
  const host = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const W = Math.max(280, width),
    L = 44,
    R = 12,
    T = 10,
    H = W < 480 ? 200 : 240,
    plotW = W - L - R;
  const px = (f: number) => L + f * plotW;
  const py = (f: number) => T + H - f * H;
  const n = (v: number) => v.toFixed(1);
  const clock = (at: number, kind: 'hour' | 'day' | 'date') =>
    kind === 'hour'
      ? new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric' })
      : kind === 'date'
        ? new Date(at * 1000).toLocaleDateString([], {
            month: 'short',
            day: 'numeric',
          })
        : new Date(at * 1000).toLocaleDateString([], { weekday: 'short' });
  const point = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    const f = (((e.clientX - box.left) / box.width) * W - L) / plotW;
    setAt(f < 0 || f > 1 ? null : f);
  };
  const atTime = at === null ? null : plan.from + at * (plan.to - plan.from);
  const readings =
    atTime === null
      ? []
      : scoresAt(series, atTime).sort((p, q) => q.score - p.score);
  const nowReadings = plan.lines
    .flatMap((line) => {
      const value = live?.get(line.id);
      return line.live !== null && value !== undefined
        ? [{ id: line.id, value }]
        : [];
    })
    .sort((p, q) => q.value - p.value);
  return (
    <div ref={host} className="scores-chart">
      {/* Which line is which (Andrew, Oct 18): the table's swatches sit far above the chart. */}
      <ul className="analysis-compare-key">
        {plan.lines.map((line) => (
          <li key={line.id}>
            <Swatch id={line.id} look={seriesLook(ids, line.id)} />
            {label(line.id)}
          </li>
        ))}
      </ul>
      <figure
        aria-label={`${unit === 'load' ? 'Load, requests per Mac serving it,' : 'Estimated pay per hour'} over the last ${windowWords(hours)}, one line per model shown`}
      >
        <svg
          viewBox={`0 0 ${W} ${T + H + 24}`}
          aria-hidden="true"
          onPointerMove={point}
          onPointerDown={point}
          onPointerLeave={(e) => e.pointerType === 'mouse' && setAt(null)}
        >
          {plan.ticks.map((tick, i) => (
            <Fragment key={tick}>
              <line
                className={i ? 'grid' : 'grid base'}
                x1={L}
                x2={L + plotW}
                y1={n(py(tick / plan.yMax))}
                y2={n(py(tick / plan.yMax))}
              />
              <text
                className="tick"
                x={L - 7}
                y={n(py(tick / plan.yMax) + 4)}
                textAnchor="end"
              >
                {tick === 0
                  ? '0'
                  : `${Number(tick.toFixed(2))}${unit === 'load' ? '' : '¢'}`}
              </text>
            </Fragment>
          ))}
          {plan.xTicks.map((t) => (
            <text
              key={t.at}
              className="tick"
              x={n(px(t.x))}
              y={T + H + 17}
              textAnchor="middle"
            >
              {clock(t.at, t.kind)}
            </text>
          ))}
          {/* The best line is drawn last, on top. */}
          {[...plan.lines].reverse().map((line) => {
            const look = seriesLook(ids, line.id);
            const color = look?.color ?? modelColor(line.id);
            const style = { stroke: color };
            return (
              <g key={line.id}>
                {line.runs.map((run, i) =>
                  run.length > 1 ? (
                    <path
                      key={i}
                      className="line"
                      d={run
                        .map(
                          ([fx, fy], k) =>
                            `${k ? 'L' : 'M'}${n(px(fx))},${n(py(fy))}`,
                        )
                        .join(' ')}
                      strokeDasharray={look ? look.dash : modelDash(line.id)}
                      style={style}
                    ></path>
                  ) : (
                    <circle
                      key={i}
                      cx={n(px(run[0][0]))}
                      cy={n(py(run[0][1]))}
                      r="1.5"
                      style={{ fill: color }}
                    />
                  ),
                )}
                {line.last && (
                  <circle
                    cx={n(px(line.last[0]))}
                    cy={n(py(line.last[1]))}
                    r="3"
                    style={{ fill: color }}
                  />
                )}
                {line.live !== null && (
                  <circle
                    className="live-ring"
                    cx={n(px(1))}
                    cy={n(py(line.live))}
                    r="4.5"
                    fill="none"
                    strokeWidth="2"
                    style={{ stroke: color }}
                  />
                )}
              </g>
            );
          })}
          {at !== null && (
            <line
              className="cursor"
              x1={n(px(at))}
              x2={n(px(at))}
              y1={T}
              y2={T + H}
            />
          )}
        </svg>
      </figure>
      {under}
      <output className="analysis-compare-readout" aria-live="polite">
        {atTime === null ? (
          nowReadings.length ? (
            <>
              <strong>Now</strong>
              {nowReadings.map((r) => (
                <span key={r.id}>
                  <Swatch id={r.id} look={seriesLook(ids, r.id)} />
                  {label(r.id)} {valueText(r.value)}
                  {sources?.get(r.id) && (
                    <>
                      {' '}
                      <SourceTag
                        source={sources.get(r.id)!}
                        title={`${label(r.id)} · ${valueText(r.value)}`}
                      />
                    </>
                  )}
                </span>
              ))}
              <small>
                Rings are now; lines are {pointWords(smooth, report.step)}{' '}
                averages
                {smooth === 20 * 60 && (report.step ?? 0) <= smooth
                  ? ', about 17 minutes behind'
                  : ''}
                .
              </small>
            </>
          ) : (
            'Touch or point at the chart to read each model.'
          )
        ) : (
          <>
            <strong>
              {new Date(atTime * 1000).toLocaleString(
                [],
                // A month of weekday names repeats, and its steps are hours wide: date and hour.
                hours > 24 * 10
                  ? { month: 'short', day: 'numeric', hour: 'numeric' }
                  : {
                      weekday: hours > 24 ? 'short' : undefined,
                      hour: 'numeric',
                      minute: '2-digit',
                    },
              )}
            </strong>
            {readings.length
              ? readings.map((r) => (
                  <span key={r.id}>
                    <Swatch id={r.id} look={seriesLook(ids, r.id)} />
                    {label(r.id)} {valueText(r.score)}
                  </span>
                ))
              : 'No reading here.'}
          </>
        )}
      </output>
    </div>
  );
}

/** Pay now for every model (the Best model table and its chart): the saved loads of the day, and
 * of 3, 7 or 30 days once `win` asks for it, priced as "Load now, by model" is. The ranking is
 * always the day's, so it does not move when the chart's window does. */
export function usePayNow(
  enabled: boolean,
  paused: boolean,
  win: ScoreWindow,
  avg: ScoreAverage = NOW_AVERAGE,
) {
  const smooth =
    SCORE_AVERAGES.find((a) => a.id === avg)?.seconds ?? SMOOTH_SECONDS;
  const hours = windowHours(win);
  const longer = win !== '1d';
  // The lines of a longer window average more than the day's (lib/model-scores WINDOW_SMOOTH).
  const chartSmooth = windowSmooth(win, smooth);
  // A read reaches back as far as the average its lines use, no further: a short average gets the
  // Mac's finer buckets (scoreRange).
  const dayRead = useScores(enabled, paused, 24, DAY_REFRESH_MS, smooth);
  const longRead = useScores(
    enabled && longer,
    paused,
    hours,
    LONG_REFRESH_MS,
    chartSmooth,
  );
  const zones = useZones(enabled, paused);
  // Each saved load becomes what this Mac is estimated to earn at it, in cents an hour.
  // The models this Mac serves are priced on its own earnings; any other is held to what Macs like
  // yours earn on it (lib/model-pay payEstimator).
  const served = dayRead.report?.serving.join('\n') ?? '';
  const dayIn = dayRead.report !== null;
  const hosting = useMemo(
    () => (dayIn ? (served ? served.split('\n') : []) : null),
    [dayIn, served],
  );
  const estimate = useMemo(
    () => (zones.view ? payEstimator(zones.view, served.split('\n')) : null),
    [zones.view, served],
  );
  const dayPay = useMemo(
    () => (dayRead.report && estimate ? toPay(dayRead.report, estimate) : null),
    [dayRead.report, estimate],
  );
  const longPay = useMemo(
    () =>
      longRead.report && estimate ? toPay(longRead.report, estimate) : null,
    [longRead.report, estimate],
  );
  // The ranking and "Pays now" are the expected pay (native/expected_pay.py), the one pay figure
  // every screen shows (Andrew, Oct 27: retire the curve). Until it arrives, or when it cannot be
  // read, a model has no figure ("–"), never the curve's: the curve counts requests and is blind
  // to their size (Qwen 3.5 9B read 0.1¢/h on it while paying about 11¢).
  const modelIds = useMemo(
    () => (dayRead.report?.models ?? []).map((m) => m.id),
    [dayRead.report],
  );
  const { expected, error: expectedError } = useExpectedPayRead(
    enabled ? modelIds : [],
  );
  const rank = useMemo(() => {
    // The models come from the day's readings; the curve's pricing no longer decides anything here
    // (a Mac whose zones cannot be read still ranks on its expected pay).
    const read = dayPay ?? dayRead.report;
    const priced = read ? rankModels(read, smooth) : [];
    return rankOnExpected(priced, expected ?? NO_EXPECTED);
  }, [dayPay, dayRead.report, smooth, expected]);
  // Read at each render, not kept: Darkbloom's catalog names can arrive after the ranking (from
  // another screen's read), and a kept copy showed "Qwen 3.8 27B MTP" here (the 1.62 review).
  const label = useMemo(() => {
    const ids = rank.map((r) => r.id);
    return (id: string) => distinctLabels(ids)(id);
  }, [rank]);
  // Each model's load over the same hours (the saved readings before pricing), as the rank reads
  // its pay: the latest mean of the last `smooth` seconds.
  const loads = useMemo(() => {
    const out = new Map<string, number>();
    if (dayRead.report)
      for (const r of rankModels(dayRead.report, smooth))
        if (r.load !== null) out.set(r.id, r.load);
    return out;
  }, [dayRead.report, smooth]);
  const raw = longer ? longRead.report : dayRead.report;
  const loadChart = useMemo(() => (raw ? toLoad(raw) : null), [raw]);
  return {
    /** The models this Mac hosts; null until the day's readings are in. */
    hosting,
    /** The day's readings: null until read (the cards' "Loading…"). */
    base: dayPay ?? dayRead.report,
    rank,
    label,
    loads,
    chart: longer ? longPay : dayPay,
    loadChart,
    error: dayRead.error || zones.error || (longer ? longRead.error : ''),
    smooth,
    chartSmooth,
    average: avg,
    /** Each model's expected pay; null until heard. */
    expected,
    /** Why the expected pay cannot be read, after a few failed reads (else ""). */
    expectedError,
    hours,
  };
}
export type PayNow = ReturnType<typeof usePayNow>;

const NO_EXPECTED: ReadonlyMap<string, Expected> = new Map();

// -- The chart as the screens draw it ------------------------------------------------------------
// The pay chart is one component wherever it appears (Andrew, Oct 22): Earnings › Overview's Model
// demand card, Analysis › Models and Control › Now under Autopilot. The lines are ScoresChart's;
// this adds what all three share: the window picker right under the plot (1 d, 3 d, 7 d, 30 d, in
// the app's pill row), the status while a window loads, and where a Mac's readings begin when that
// is inside the window. The window is remembered (lib/pay-window-store.ts) and the same on every
// screen.

/** What the chart is called on every screen. */
export const PAY_CHART_TITLE = 'Expected pay by model';

/** The ranked ranges' title, where the curve's lines were (Andrew, Oct 27). */
export const PAYS_NOW_TITLE = 'Pays now, by model';

/** The window picker: the pill row Demand over time uses (.demand-glance-ranges). */
export function PayWindowPicker({
  value,
  onChange,
  windows = SCORE_WINDOWS,
}: {
  value: ScoreWindow;
  onChange: (win: ScoreWindow) => void;
  /** The windows offered; Expected pay over time stops at 7 d. */
  windows?: typeof SCORE_WINDOWS;
}) {
  return (
    <div
      className="demand-glance-ranges pay-window"
      role="group"
      aria-label="Chart window"
    >
      {windows.map((w) => (
        <button
          key={w.id}
          type="button"
          aria-pressed={value === w.id}
          onClick={() => onChange(w.id)}
        >
          {w.label}
        </button>
      ))}
    </div>
  );
}

export function PayOverTimeChart({
  pay,
  report = pay.chart,
  win,
  onWin,
  unit = 'cents',
  live,
  windows,
  sources,
}: {
  /** usePayNow's readings, read for `win`. */
  pay: PayNow;
  /** What is drawn: pay (the default) or, on Analysis, load. */
  report?: ScoreReport | null;
  win: ScoreWindow;
  onWin: (win: ScoreWindow) => void;
  unit?: 'cents' | 'load';
  /** Each model's figure right now: a ring at the right edge. */
  live?: ReadonlyMap<string, number>;
  windows?: typeof SCORE_WINDOWS;
  /** Each model's expected pay now: its source tag beside the Now reading. */
  sources?: ReadonlyMap<string, Expected>;
}) {
  const ids = useMemo(() => defaultShown(pay.rank), [pay.rank]);
  const picker = (
    <PayWindowPicker value={win} onChange={onWin} windows={windows} />
  );
  const since = readingsStart(report, pay.hours);
  return (
    <div className="pay-over-time">
      {report && ids.length ? (
        <ScoresChart
          report={report}
          ids={ids}
          hours={pay.hours}
          smooth={pay.chartSmooth}
          label={pay.label}
          unit={unit}
          live={live}
          under={picker}
          sources={sources}
        />
      ) : (
        <div className="scores-chart">
          <output className="analysis-compare-note pay-over-time-status">
            {pay.error || (report ? 'Collecting.' : 'Loading…')}
          </output>
          {picker}
        </div>
      )}
      {since && <p className="pay-over-time-since">{since}</p>}
    </div>
  );
}

/** Each model's logged expected pay in cents an hour (GET /api/expected-pay/history, the
 * per-minute log native/expected_log.py writes), read while `enabled`: the history of the one
 * figure Pays now shows. For show only; the Manager never reads it (Andrew, Oct 28). */
function useExpectedHistory(enabled: boolean, paused: boolean, hours: number) {
  const [read, setRead] = useState<{
    hours: number;
    report: ScoreReport;
  } | null>(null);
  const [error, setError] = useState('');
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const to = Math.floor(Date.now() / 1000);
        const res = await fetch(
          `/api/expected-pay/history?from=${to - hours * 3600}&to=${to}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok)
          throw Error('Expected pay history could not be loaded. Retrying.');
        const value = readScores(await res.json());
        if (!value)
          throw Error('Expected pay history came back incomplete. Retrying.');
        return value;
      },
      onValue: (value) => {
        setRead({ hours, report: value });
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: hours > 24 ? LONG_REFRESH_MS : DAY_REFRESH_MS,
      timeoutMs: TIMEOUT_MS,
      retryMs: RETRY_MS,
      repeat: !paused,
    });
  }, [enabled, active, pageVisible, paused, hours]);
  return { report: read?.hours === hours ? read.report : null, error };
}

/** Overview's Model demand card (Andrew, Oct 28): Expected pay by model over time, under Pays now
 * since Oct 29. The lines are the logged expected pay, the
 * rings the same figure now. Labelled as estimates; display only, nothing switches on it. */
export function ExpectedPayOverTime({
  pay,
  enabled,
  paused,
  win,
  onWin,
}: {
  /** usePayNow's day read: which models, their names and the expected pay now. */
  pay: PayNow;
  enabled: boolean;
  paused: boolean;
  win: ScoreWindow;
  onWin: (win: ScoreWindow) => void;
}) {
  const shownWin = expectedWindow(win);
  const hours = windowHours(shownWin);
  const { report, error } = useExpectedHistory(enabled, paused, hours);
  const live = useMemo(() => {
    const out = new Map<string, number>();
    pay.expected?.forEach((e, id) => out.set(id, e.usdPerHour * 100));
    return out;
  }, [pay.expected]);
  const empty = !!report && !report.history.length;
  const chartPay = {
    ...pay,
    hours,
    chartSmooth: windowSmooth(shownWin, pay.smooth),
    error:
      error ||
      (empty
        ? 'Nothing logged yet. Lines start once BloomGauge has logged expected pay for a while.'
        : ''),
  };
  return (
    <div className="expected-over-time">
      <h3>
        {PAY_CHART_TITLE}
        <span className="estimate-tag">estimates</span>
        <InfoTip label="About Expected pay by model" className="align-start">
          The same number as Pays now, logged every minute while the Manager
          runs, so you can see how
          each model’s pay moved over the last day, 3 days or week; the ring is
          the number now. Use it to spot a model that is rising or fading; the
          Manager does not switch on this graph.
        </InfoTip>
      </h3>
      <p className="demand-sub">
        Per warm hour, over time.
      </p>
      {/* Ben Buschmann's credit sits on this graph, the expected earnings over time his scores
          inspired in 1.64 (Andrew, Oct 29), not on Which model pays best. */}
      <p className="model-scores-credit">
        Idea from{' '}
        <a href={BEN_URL} target="_blank" rel="noopener noreferrer">
          Ben Buschmann’s Darkbloom model scores&nbsp;↗
        </a>
      </p>
      <PayOverTimeChart
        pay={chartPay}
        report={empty ? null : report}
        win={shownWin}
        onWin={onWin}
        live={live}
        windows={EXPECTED_WINDOWS}
        sources={pay.expected ?? undefined}
      />
    </div>
  );
}

/** What this Mac was paid on a model in the picked period (the Manager's evidence): dollars per
 * hour serving, the hours behind it, and whether they are enough to compare (else few). */
export type OwnPay = { usd: number | null; hours: number; firm: boolean };

/** Analysis › Models (redesign pass 2): the answer first. Which model pays best now, and every
 * model with its load, its estimated pay now (lib/model-scores.ts readings priced as in "Load
 * now, by model", lib/model-pay.ts) and what this Mac was paid on it in the period; then
 * `children` (the best model at each load, Andrew's Analysis goal of Oct 14); then every model's
 * load over time. Ben Buschmann's credit sits on Overview's Expected pay by model (Andrew, Oct 29). One
 * model's page is picked in the Model dropdown above. */
export function ModelScores({
  pay,
  enabled,
  paused,
  own,
  ownReady,
  win,
  onWin,
  children,
}: {
  /** usePayNow's readings, which the model page reads too. */
  pay: PayNow;
  /** The page is showing. */
  enabled: boolean;
  paused: boolean;
  /** This Mac's pay by model in the picked period. */
  own: Record<string, OwnPay>;
  /** False while the picked period has not loaded: the You column waits. */
  ownReady: boolean;
  /** The chart's window (1 d, 3 d, 7 d, 30 d), picked under the chart; usePayNow read it. */
  win: ScoreWindow;
  onWin: (win: ScoreWindow) => void;
  children?: ReactNode;
}) {
  const { base, rank, label, loads, loadChart, error, expected } = pay;
  // Pays now as its range where the expected pay is heard ("10–24¢/h").
  const payText = (id: string, cents: number) => {
    const e = expected?.get(id);
    return `${e ? bandText(e) : centsText(cents)}/h`;
  };
  // The usual week of each model's load, for the arrows (the rule Overview's bar uses).
  const hourly = useHourlyLoads(paused, enabled);
  const shown = useMemo(() => defaultShown(rank), [rank]);
  const top = rank.find(hasScore);
  const youText = (id: string) => {
    const p = own[id];
    return ownReady && p && p.hours > 0 && p.usd != null
      ? `${centsText(p.usd * 100)}/h`
      : '–';
  };
  const now = Date.now() / 1000;
  const trend = (id: string) => {
    const load = loads.get(id);
    const usual = load == null ? null : usualRange(hourly, id, now, load);
    return !usual || load == null
      ? null
      : load > usual.hi
        ? 'up'
        : load < usual.lo
          ? 'down'
          : null;
  };
  return (
    <>
      <section
        className="panel model-scores"
        aria-label="Models"
        hidden={!enabled}
      >
        <div className="panel-heading">
          <div>
            <h2>Which model pays best</h2>
          </div>
        </div>
        {/* The page's answer, under its plain title (spec §4 Models). */}
        {top && (
          <p className="analysis-compare-explain">
            <strong>{label(top.id)} pays best now.</strong>{' '}
            {payText(top.id, top.score)}
            {expected?.get(top.id) && (
              <>
                {' '}
                <SourceTag
                  source={expected.get(top.id)!}
                  title={`${label(top.id)} · ${payText(top.id, top.score)}`}
                />
              </>
            )}
            .{top.serving ? ' You’re serving it.' : ''}
          </p>
        )}
        {base && error && (
          <output className="analysis-compare-note">{error}</output>
        )}
        {!base ? (
          <output className="analysis-compare-note">
            {error || 'Loading…'}
          </output>
        ) : !rank.length ? (
          <output className="analysis-compare-note">
            Collecting. Pay appears about 12 minutes after Darkbloom connects.
          </output>
        ) : (
          <>
            <div className="scores-rank-head" aria-hidden="true">
              <span>Model</span>
              <span className="scores-cols">
                <span>Load</span>
                {/* Its window named: "Right now" under Best model at each load is the load
                    now, so the two can differ (the 1.62 review). */}
                <span>Pays now</span>
                <span>You</span>
              </span>
            </div>
            <ul className="scores-rank">
              {rank.map((r) => {
                const p = own[r.id];
                const you = youText(r.id);
                // Too few hours on this Mac to compare: the number in gray, its hours named.
                const few = you !== '–' && !p?.firm;
                const load = loads.get(r.id);
                const way = trend(r.id);
                const look = seriesLook(shown, r.id);
                return (
                  <li key={r.id}>
                    <div className="scores-row">
                      <span className="scores-name">
                        {/* Its line's colour on Over time; a model not drawn there keeps the
                            space, so the names line up. */}
                        {look ? (
                          <Swatch id={r.id} look={look} />
                        ) : (
                          <span
                            className="analysis-compare-swatch"
                            aria-hidden="true"
                          />
                        )}
                        {label(r.id)}
                        {r.serving && (
                          <span className="scores-serving">serving</span>
                        )}
                      </span>
                      <span className="scores-cols">
                        <span className="scores-load">
                          {load == null ? '–' : loadText(load)}
                          {way && (
                            <span className={`scores-trend ${way}`}>
                              {way === 'up' ? '↑' : '↓'}
                            </span>
                          )}
                        </span>
                        <span className="scores-value">
                          {r.score === null ? '–' : payText(r.id, r.score)}
                          {r.score !== null && expected?.get(r.id) && (
                            <SourceTag
                              source={expected.get(r.id)!}
                              title={`${label(r.id)} · ${payText(r.id, r.score)}`}
                              className="align-end"
                            />
                          )}
                        </span>
                        <span
                          className={few ? 'scores-you rough' : 'scores-you'}
                        >
                          {you}
                          {you !== '–' && (
                            <small>
                              {few ? 'only ' : ''}
                              {Math.round(p!.hours)} h
                            </small>
                          )}
                        </span>
                      </span>
                    </div>
                  </li>
                );
              })}
            </ul>
            <p className="analysis-compare-note">
              Load ↑↓ when outside its usual week. Pays now is the estimate for the next hour; its tag
              says where it comes from (more bars, more accurate; tap for
              detail). You is what this Mac was paid in the period.
            </p>
          </>
        )}
      </section>
      {children}
      <section
        className="panel model-scores"
        aria-label="Over time"
        hidden={!enabled || !rank.length}
      >
        <div className="panel-heading">
          <div>
            {/* Load only: the pay lines were the curve (retired Oct 27); the expected pay's own
                history comes back in 1.66, once the app logs it hourly (C2). */}
            <h2>Load over time</h2>
          </div>
        </div>
        <PayOverTimeChart
          pay={pay}
          report={loadChart}
          win={win}
          onWin={onWin}
          unit="load"
        />
        <p className="analysis-compare-note">
          Each model’s load. The best five models and yours.
        </p>
      </section>
    </>
  );
}
