'use client';
import { useEffect, useState, type ReactNode } from 'react';
import {
  CartesianGrid,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  validBaselineReport,
  type BaselineReport,
  type ConditionalBaseline,
} from '@/lib/optimizer-response';
import {
  demandHistoryLearning,
  demandHistoryNote,
} from '@/lib/demand-baselines';
import {
  caveats,
  classLabel,
  methodNote,
  networkPoints,
  noLoadedMacs,
  weekMix,
} from '@/lib/macs-like-yours';
import { useScreenActive } from './app-navigation';
import { useNetworkView } from './macs-like-yours';
import { NetworkHistory } from './network-history';
import { thinHistory } from '@/lib/network-history';
import {
  badgeText,
  networkEstimate,
  startingCurveFor,
  networkRateText,
  NONE_LOADED,
  sourceText,
} from '@/lib/network-estimate';
import {
  bounds,
  Choice,
  money,
  num,
  shortModel,
  type Range,
  plural,
} from './shared';
import type { DemandAutoData } from './demand-auto';
import { tokensPerHourLabel } from '@/lib/hero-traffic';
import { centsText } from '@/lib/model-pay';

/** Tokens/hour, the glossary's one tokens figure (never tokens/s): '—' when unknown. */
const tokensHour = (perSecond: number | null | undefined) =>
  perSecond == null || !Number.isFinite(perSecond)
    ? '—'
    : tokensPerHourLabel(perSecond * 3600);

/** Pay per hour reads in cents, as on the rest of Analysis (polish 1.62); the report carries
 * USD per hour, converted here for display only. */
const cents = (usd: number | null | undefined) =>
  usd == null || !Number.isFinite(usd) ? '—' : centsText(usd * 100);
const perHour = (usd: number | null | undefined) =>
  usd == null || !Number.isFinite(usd) ? '—' : `${cents(usd)}/h`;

const date = (at: number) =>
  new Date(at * 1000).toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
const scopes: Record<string, string> = {
  weekday_time: 'Same day of week · nearby time',
  daytype_time: 'Same weekday/weekend · nearby time',
  similar_demand: 'Similar demand · all times of day',
};
const metrics = {
  usdPerHour: '¢ per warm hour',
  requestsPerMinute: 'Local requests / minute',
  tokensPerSecond: 'Local output tokens / second',
};
type Metric = keyof typeof metrics;
type Period = BaselineReport['periods'][number];

function MatchedReadout({ value }: { value: ConditionalBaseline }) {
  return (
    <div className="conditional-readout">
      <strong>
        {value.forecastUsable
          ? 'Repeated comparable paid history'
          : 'Still learning comparable demand'}
      </strong>
      <span>
        {num(value.hours, 1)} matched warm hours · {value.days} dates ·{' '}
        {value.blocks} substantial periods
      </span>
      <span>{scopes[value.scope] ?? value.scope}</span>
      {value.hours > 0 && (
        <span>
          {perHour(value.usdPerHour)} · {num(value.requestsPerMinute, 2)}{' '}
          requests / min · {tokensHour(value.tokensPerSecond)} tokens / hour
          observed
        </span>
      )}
      <small>{value.reason}</small>
      {value.matchingCoverage != null && (
        <small>
          {num(value.matchingCoverage * 100)}% network coverage in comparison
          periods · {num(value.otherDemandHours, 1)}h at other demand ·{' '}
          {num(value.unknownDemandHours, 1)}h without paired demand. Unrelated
          history does not dilute this comparison.
        </small>
      )}
    </div>
  );
}

export function DemandBaselines({
  range,
  paused,
  enabled,
  auto,
  children,
  model: picked,
  onModel,
  fixed = false,
}: {
  range: Range;
  paused: boolean;
  enabled: boolean;
  auto?: DemandAutoData;
  /** Shown between the graph with its tiles and the period tables. */
  children?: ReactNode;
  /** The model shown, when the page keeps it (Analysis > One model shares it with the chart
   * below); '' asks for the one on this Mac. Left out, the block keeps its own. */
  model?: string;
  onModel?: (id: string) => void;
  /** A model's own page (Analysis, 1.63): the model is the page's, so no model picker. */
  fixed?: boolean;
}) {
  const [ownModel, setOwnModel] = useState('');
  const model = picked ?? ownModel;
  const setModel = onModel ?? setOwnModel;
  const [metric, setMetric] = useState<Metric>('usdPerHour');
  const [saved, setSaved] = useState<{
    key: string;
    data: BaselineReport | null;
    error: string;
  } | null>(null);
  const [page, setPage] = useState(0);
  const key = JSON.stringify([range, model]);
  const data = saved?.key === key ? saved.data : null;
  const error = saved?.key === key ? saved.error : '';
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible || !enabled || (paused && data)) return;
    return startChartPolling({
      load: async (signal) => {
        const { start, end } = bounds(range);
        const res = await fetch(
          `/api/optimizer/baselines?from=${start}&to=${end}${model ? `&model=${encodeURIComponent(model)}` : ''}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok)
          throw Error(
            'Demand comparisons could not be refreshed. Saved readings may be out of date.',
          );
        const value: unknown = await res.json();
        if (!validBaselineReport(value))
          throw Error('Demand comparisons returned incomplete data. Retrying.');
        return value;
      },
      onValue: (value) => setSaved({ key, data: value, error: '' }),
      onError: (problem) =>
        setSaved((old) => ({
          key,
          data: old?.key === key ? old.data : null,
          error: problem.message,
        })),
      intervalMs: 30000,
      repeat: !paused,
    });
    // A new range loads once while paused; old ranges cannot be relabeled.
  }, [key, range, model, paused, active, visible, enabled]);
  useEffect(() => setPage(0), [key]);
  const live = auto?.opportunities.find((r) => r.model === data?.model);
  const stale = !!error || (!!data && Date.now() / 1000 - data.at > 90);
  const sorted = [...(data?.periods ?? [])].reverse();
  // A new install: say what fills this in, not an empty chart (Slack, Oct 1).
  const learning = !!data && demandHistoryLearning(data, range.end == null);
  // B44: until then, the chart's place shows the network's hours for Macs like yours, labelled
  // as theirs, not this Mac's.
  // A model this Mac has too little paired history on (lib/network-history thinHistory) also
  // shows the network's history for it, and a named estimate where its pace is unknown.
  const thin = !!data && thinHistory(data);
  const { data: network } = useNetworkView(
    (learning || thin) && enabled,
    paused,
  );
  const paceEstimate =
    data?.model && data.summary.usdPerHour == null
      ? networkEstimate(data.model, null, network, Date.now() / 1000, false, {
          // BloomGauge's starting curve for this Mac's class joins the chain (b52).
          curve: startingCurveFor(data.startingCurves, data.model),
        })
      : null;
  // The chosen model, or (no model to choose yet) the one on this Mac.
  const shownModel = data?.model ?? network?.currentModel ?? null;
  const networkModel = network?.models.find((m) => m.id === shownModel);
  // No Macs of the class have it loaded: no $0 dots, it says so (Andrew, Oct 3).
  const networkNoneLoaded =
    !!network && !!networkModel && noLoadedMacs(network, networkModel);
  const networkDots =
    network && networkModel && !(networkNoneLoaded && metric === 'usdPerHour')
      ? networkPoints(networkModel, network.start, metric)
      : [];
  const networkCounted =
    network && networkModel ? methodNote(weekMix(network, networkModel)) : null;
  const networkClass = classLabel(networkModel?.cls ?? network?.cell);
  const pageCount = Math.max(1, Math.ceil(sorted.length / 20));
  const currentPage = Math.min(page, pageCount - 1);
  const chartPoint = (p: Period) => (
    <div className="baseline-tooltip">
      <strong>{date(p.at)}</strong>
      <div>
        {perHour(p.usdPerHour)} · {num(p.hours * 60, 0)} warm min
      </div>
      <div>
        Load {num(p.pressure, 2)} · {num(p.active, 1)} active ·{' '}
        {num(p.warm, 1)} warm providers
      </div>
      <div>
        {num(p.requestsPerMinute, 2)} local req / min ·{' '}
        {tokensHour(p.tokensPerSecond)} tokens / hour
      </div>
    </div>
  );
  return (
    <div className="demand-baselines">
      <div className="baseline-toolbar">
        {!fixed && (
          <label>
            Model
            <Choice
              value={data?.model ?? model}
              label="Demand comparison model"
              onChange={setModel}
              options={(
                data?.models ??
                saved?.data?.models ??
                (model ? [{ id: model }] : [])
              ).map((r) => ({ value: r.id, label: shortModel(r.id) }))}
            />
          </label>
        )}
        <label>
          Outcome
          <Choice
            value={metric}
            label="Demand comparison outcome"
            onChange={(v) => setMetric(v as Metric)}
            options={Object.entries(metrics).map(([value, label]) => ({
              value,
              label,
            }))}
          />
        </label>
      </div>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {!data ? (
        <p className="muted">
          {error
            ? 'This selection has no saved response.'
            : 'Pairing warm work with network observations…'}
        </p>
      ) : (
        <>
          <div className="baseline-chart-heading">
            <strong>{metrics[metric]} versus Load</strong>
            <span className="small muted">
              {stale
                ? 'Saved data · stale'
                : paused
                  ? 'Paused view'
                  : 'Observed history'}{' '}
              · {num(data.periodSeconds / 60)}m periods
            </span>
          </div>
          {learning ? (
            <>
              <div
                className={`empty baseline-learning${networkDots.length ? ' with-network' : ''}`}
                role="status"
              >
                <span>{demandHistoryNote}</span>
                {/* 1.63: Macs like yours is a switch on Pay at each load, above. */}
                <span>
                  Meanwhile, Pay at each load shows what Macs like yours get.
                </span>
              </div>
              {networkNoneLoaded && metric === 'usdPerHour' && (
                <p className="baseline-network-label">
                  {caveats.noneLoaded(
                    networkModel?.standIn
                      ? (network?.standIn?.cell ?? null)
                      : null,
                    !networkModel?.standIn,
                  )}
                  , so there are no $ figures for it.
                </p>
              )}
              {networkDots.length > 0 && active && visible && enabled && (
                <div className="baseline-network">
                  <p className="baseline-network-label">
                    Network data for {networkClass} Macs running{' '}
                    {shownModel ? shortModel(shownModel) : 'this model'} alone,
                    not this Mac’s:{' '}
                    {metric === 'usdPerHour'
                      ? 'estimated ¢/h per Mac at list price'
                      : 'requests / minute per Mac'}
                    , one dot per hour of the last 7 days.
                    {networkCounted ? ` ${networkCounted}` : ''}
                    {network?.standIn && networkModel?.standIn
                      ? ` ${network.standIn.ownData ? `Too few ${classLabel(network.standIn.for)} Macs run it alone yet; these are estimated from ${classLabel(network.standIn.cell)} Macs` : network.standIn.label}, dollars scaled to this Mac’s memory speed, so real pay can be well off them.`
                      : ''}
                  </p>
                  <div
                    className="baseline-chart"
                    role="img"
                    aria-label={`Network data for ${networkClass} Macs, not this Mac: ${metrics[metric]} versus Load, hourly.`}
                  >
                    <ResponsiveContainer
                      width="100%"
                      height="100%"
                      minWidth={0}
                      initialDimension={{ width: 600, height: 250 }}
                    >
                      <ScatterChart
                        margin={{ top: 12, right: 12, bottom: 12, left: 0 }}
                      >
                        <CartesianGrid
                          stroke="var(--c-263642)"
                          strokeDasharray="3 6"
                        />
                        <XAxis
                          type="number"
                          dataKey="pressure"
                          name="Load"
                          domain={[0, 'auto']}
                          tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                          tickFormatter={(v) => num(v, 1)}
                          tickCount={5}
                        />
                        <YAxis
                          type="number"
                          dataKey="value"
                          domain={[0, 'auto']}
                          tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                          tickFormatter={(v) =>
                            metric === 'usdPerHour' ? cents(v) : num(v, 1)
                          }
                          width={62}
                        />
                        <Tooltip
                          cursor={{ strokeDasharray: '3 3' }}
                          content={({ active: on, payload }) => {
                            const p = on ? payload?.[0]?.payload : null;
                            return p ? (
                              <div className="baseline-tooltip">
                                <strong>{date(p.at)} · network</strong>
                                <div>
                                  {metric === 'usdPerHour'
                                    ? `${perHour(p.value)} per Mac (estimate)`
                                    : `${num(p.value, 2)} requests / min per Mac`}
                                </div>
                                <div>Load {num(p.pressure, 2)}</div>
                              </div>
                            ) : null;
                          }}
                        />
                        <Scatter
                          name="Macs like yours"
                          fill="var(--c-9bacb9)"
                          fillOpacity={0.6}
                          isAnimationActive={false}
                          data={networkDots}
                        />
                      </ScatterChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              )}
            </>
          ) : data.periods.length && active && visible && enabled ? (
            <div
              className="baseline-chart"
              role="img"
              aria-label={`${metrics[metric]} versus Load. Exact readings in the period table below.`}
            >
              <ResponsiveContainer
                width="100%"
                height="100%"
                minWidth={0}
                initialDimension={{ width: 600, height: 250 }}
              >
                <ScatterChart
                  key={`${key}-${metric}`}
                  margin={{ top: 12, right: 12, bottom: 12, left: 0 }}
                >
                  <CartesianGrid
                    stroke="var(--c-263642)"
                    strokeDasharray="3 6"
                  />
                  <XAxis
                    type="number"
                    dataKey="pressure"
                    name="Load"
                    domain={[0, 'auto']}
                    tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                    tickFormatter={(v) => num(v, 1)}
                    tickCount={5}
                  />
                  <YAxis
                    type="number"
                    dataKey={metric}
                    name={metrics[metric]}
                    domain={[0, 'auto']}
                    tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                    tickFormatter={(v) =>
                      metric === 'usdPerHour' ? cents(v) : num(v, 1)
                    }
                    width={62}
                  />
                  <Tooltip
                    cursor={{ strokeDasharray: '3 3' }}
                    content={({ active, payload }) =>
                      active && payload?.[0]?.payload
                        ? chartPoint(payload[0].payload as Period)
                        : null
                    }
                  />
                  <Scatter
                    name="Weekday"
                    fill="var(--c-82efb5)"
                    fillOpacity={0.75}
                    isAnimationActive={false}
                    data={data.periods.filter(
                      (p) => ![0, 6].includes(new Date(p.at * 1000).getDay()),
                    )}
                  />
                  <Scatter
                    name="Weekend"
                    // Purple is for typical or forecast only (1.63).
                    fill="var(--c-f3c57e)"
                    fillOpacity={0.75}
                    isAnimationActive={false}
                    data={data.periods.filter((p) =>
                      [0, 6].includes(new Date(p.at * 1000).getDay()),
                    )}
                  />
                </ScatterChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="notice">
              {data.periods.length
                ? 'Chart hidden while this screen is inactive.'
                : 'No paired warm work and network readings in this period. Missing overlap is unknown, not $0.'}
            </p>
          )}
          <div className="baseline-chart-caption">
            <span>Network (active + queued) / warm providers →</span>
            {learning && networkDots.length > 0 ? (
              <span>
                <i className="network-dot" /> {networkClass} Macs (network, not
                this Mac)
              </span>
            ) : (
              <span>
                <i className="weekday-dot" /> Weekday{' '}
                <i className="weekend-dot" /> Weekend
              </span>
            )}
          </div>
          <p className="footnote">
            What this Mac actually earned at each model’s observed demand.
            Choose a model and period to compare paid ¢/h and traffic. Each dot
            groups observations from one time period; empty time is left out.
          </p>
          <div className="baseline-stats">
            <div>
              <span>Paired warm time</span>
              <strong>{num(data.summary.hours, 1)}h</strong>
              <small>
                {num(data.baseline.coverage * 100, 0)}% of covered warm history
                · {plural(data.summary.days, 'date')}
              </small>
            </div>
            <div className={paceEstimate?.pay ? 'network' : undefined}>
              <span>Observed paid</span>
              {paceEstimate?.pay ? (
                <>
                  <strong className="network-rate">
                    {networkRateText(paceEstimate, cents)}
                    <small>/h</small>
                  </strong>
                  <small>
                    <b className="network-badge">
                      {badgeText(paceEstimate.pay)}
                    </b>
                    from {sourceText(paceEstimate.pay)}, not this Mac’s history
                  </small>
                </>
              ) : (
                <>
                  <strong>
                    {cents(data.summary.usdPerHour)}
                    <small>/h</small>
                  </strong>
                  <small>
                    {money(data.summary.usd)} matched inference credits
                  </small>
                  {paceEstimate?.noPay === 'none-loaded' && (
                    <small>{NONE_LOADED}.</small>
                  )}
                </>
              )}
            </div>
            <div>
              <span>Local traffic received</span>
              <strong>
                {num(data.summary.requestsPerMinute, 2)}
                <small> / min</small>
              </strong>
              <small>
                {tokensHour(data.summary.tokensPerSecond)} output tokens / hour
                ·{' '}
                {data.summary.busyPercent == null
                  ? '—'
                  : num(100 - data.summary.busyPercent, 0) + '%'}{' '}
                idle
              </small>
            </div>
          </div>
          {thin && enabled && data.model && (
            <NetworkHistory
              model={data.model}
              name={shortModel(data.model)}
              view={network}
              paused={paused}
            />
          )}
        </>
      )}
      {children}
      {data && (
        <>
          <details className="baseline-detail" open>
            <summary>Demand bands · selected period</summary>
            <div
              className="baseline-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Observed outcomes by demand band; scroll for all metrics"
            >
              <table>
                <thead>
                  <tr>
                    <th>Load</th>
                    <th>Active</th>
                    <th>Warm</th>
                    <th>¢/h</th>
                    <th>Req / min</th>
                    <th>Tokens / h</th>
                    <th>Warm hours</th>
                    <th>Dates</th>
                  </tr>
                </thead>
                <tbody>
                  {data.bands.map((r) => (
                    <tr key={r.low}>
                      <th>
                        {r.high === null ? `${r.low}+` : `${r.low}–<${r.high}`}
                      </th>
                      <td>{num(r.active, 1)}</td>
                      <td>{num(r.warm, 1)}</td>
                      <td>{cents(r.usdPerHour)}</td>
                      <td>{num(r.requestsPerMinute, 2)}</td>
                      <td>{tokensHour(r.tokensPerSecond)}</td>
                      <td>{num(r.hours, 1)}</td>
                      <td>{r.days}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <details className="baseline-detail">
            <summary>
              Compare individual periods · {data.periods.length}
            </summary>
            <p className="footnote">
              Only paired warm minutes count within each{' '}
              {num(data.periodSeconds / 60)}-minute period. Partial periods show
              their actual warm time.
            </p>
            <div
              className="baseline-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Individual observed periods"
            >
              <table>
                <thead>
                  <tr>
                    <th>Local period start</th>
                    <th>Load</th>
                    <th>Active</th>
                    <th>Warm</th>
                    <th>¢/h</th>
                    <th>Req / min</th>
                    <th>Tokens / h</th>
                    <th>Warm min</th>
                  </tr>
                </thead>
                <tbody>
                  {sorted
                    .slice(currentPage * 20, (currentPage + 1) * 20)
                    .map((r) => (
                      <tr key={r.at}>
                        <th>{date(r.at)}</th>
                        <td>{num(r.pressure, 2)}</td>
                        <td>{num(r.active, 1)}</td>
                        <td>{num(r.warm, 1)}</td>
                        <td>{cents(r.usdPerHour)}</td>
                        <td>{num(r.requestsPerMinute, 2)}</td>
                        <td>{tokensHour(r.tokensPerSecond)}</td>
                        <td>{num(r.hours * 60, 0)}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
            <div className="baseline-pagination">
              <button
                disabled={!currentPage}
                onClick={() => setPage(currentPage - 1)}
              >
                Newer
              </button>
              <span>
                {currentPage + 1} / {pageCount}
              </span>
              <button
                disabled={currentPage >= pageCount - 1}
                onClick={() => setPage(currentPage + 1)}
              >
                Older
              </button>
            </div>
          </details>
          <h3>Matching today’s demand · selected period</h3>
          <MatchedReadout value={data.baseline} />
          {data.baseline.current && (
            <p className="small muted">
              Current network: {num(data.baseline.current.pressure, 2)} load /
              warm · {num(data.baseline.current.active, 1)} active requests ·{' '}
              {num(data.baseline.current.warm, 1)} warm providers.
            </p>
          )}
          {live?.conditional && (
            <div className="baseline-optimizer-note">
              <strong>Manager now · last 30 days</strong>
              <p>
                {Date.now() / 1000 - (auto?.at ?? 0) > 90
                  ? 'Saved decision · waiting for fresh Manager readings.'
                  : live.estimate?.forecastUsable
                    ? 'Comparable history supports a conservative earnings forecast.'
                    : live.conditional.usable
                      ? 'Comparable history exists, but not enough evidence for an earnings forecast.'
                      : 'History is still limited.'}
              </p>
              <span>{num(live.conditional.hours, 1)} matched hours</span>
            </div>
          )}
          <p className="footnote">
            {data.scope}. {data.method} Comparisons show association, not
            guaranteed future earnings. Similar demand uses pressure, active
            requests, total load and warm provider count within a factor of two;
            near-zero counts allow a difference of one. Nearby local time is
            preferred once repeated observations exist.
          </p>
        </>
      )}
    </div>
  );
}
