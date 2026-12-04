'use client';
import { useEffect, useMemo, useState } from 'react';
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { distinctLabels } from '@/lib/model-label';
import {
  caveats,
  classLabel,
  competition,
  demandNow,
  isGemma,
  lastDay,
  latest,
  macCompare,
  MIN_BIN_HOURS,
  multiDetail,
  multiGemmaLower,
  multiNone,
  multiRowFor,
  multiSpan,
  multiSummary,
  methodNote,
  noLoadedMacs,
  orderModels,
  OWN_MIN_HOURS,
  payByDemand,
  payEstimate,
  sinceDay,
  typicalNote,
  ratioLabel,
  readModelLoaded,
  readViewLoaded,
  readViewMulti,
  readViewStandIn,
  standInRange,
  validNetworkView,
  weekMix,
  whyLabel,
  zeroShare,
  type NetworkView,
  type NetworkViewModel,
} from '@/lib/macs-like-yours';
import { useScreenActive } from './app-navigation';
import { age, money, num } from './shared';
import { centsText } from '@/lib/model-pay';

// Demand & earnings links here with its model: the Demand screen opens this tab on that model.
let pendingTab = false,
  pendingModel: string | null = null;
export function requestMacsLikeYours(model: string | null = null) {
  pendingTab = true;
  pendingModel = model;
  window.dispatchEvent(new Event('bloom:macs-like-yours'));
}
/** True once after a request: the Demand screen opens on this tab. */
export function takeMacsLikeYoursTab() {
  const tab = pendingTab;
  pendingTab = false;
  return tab;
}
function takeModel() {
  const model = pendingModel;
  pendingModel = null;
  return model;
}

const pct = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? '—' : `${Math.round(v * 100)}%`;
const hourLabel = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric' });
/** "7-day average", or "average since Oct 25" when the pay changed within the 7 days. */
const averageName = (since: number | null) =>
  since ? `average since ${sinceDay(since)}` : '7-day average';
const timeLabel = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });

/** Loads /api/network/view while `enabled` (shared with Demand & earnings' empty chart). */
export function useNetworkView(enabled: boolean, paused = false) {
  const [data, setData] = useState<NetworkView | null>(null),
    [error, setError] = useState('');
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !visible || (paused && data)) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch('/api/network/view', {
          signal,
          cache: 'no-store',
        });
        if (!res.ok)
          throw Error('Macs like yours could not be refreshed. Retrying.');
        const value: unknown = await res.json();
        if (!validNetworkView(value))
          throw Error('Macs like yours returned incomplete data. Retrying.');
        return {
          ...value,
          standIn: readViewStandIn(value.standIn),
          multi: readViewMulti(value.multi),
          loaded: readViewLoaded(value.loaded),
          models: value.models.map((m) => readModelLoaded(m, value.hours)),
        };
      },
      onValue: (value) => {
        setData(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: 60000,
      repeat: !paused,
      issueContext: 'network',
    });
  }, [enabled, active, visible, paused]);
  return { data, error };
}

export function MacsLikeYoursPanel({ paused }: { paused: boolean }) {
  const { data, error } = useNetworkView(true, paused);
  const [focus, setFocus] = useState<string | null>(takeModel);
  useEffect(() => {
    const show = () => {
      const model = takeModel();
      if (model) setFocus(model);
    };
    window.addEventListener('bloom:macs-like-yours', show);
    return () => window.removeEventListener('bloom:macs-like-yours', show);
  }, []);
  const label = useMemo(
    () => distinctLabels((data?.models ?? []).map((m) => m.id)),
    [data],
  );
  const models = data ? orderModels(data.models, data.currentModel, label) : [];
  const fitting = models.filter((m) => m.fits);
  const selected =
    fitting.find((m) => m.id === focus) ??
    fitting.find((m) => m.id === data?.currentModel) ??
    fitting[0];
  const cls = data?.cell ?? null;
  // No data for this class yet: the page is about its stand-in's Macs, and says so.
  const whole = data?.standIn && !data.standIn.ownData ? data.standIn : null;
  const shownClass = whole?.cell ?? cls;
  // The Several models block shows (status ok, a Mac offering 2+ models, the file has the field).
  const several = data?.status === 'ok' && !!multiRowFor(data.multi);
  return (
    <section className="macs-like-yours" aria-label="Macs like yours">
      <div className="mly-heading">
        <div className="eyebrow">MACS LIKE YOURS</div>
        <h2>
          {shownClass
            ? `What ${classLabel(shownClass)} Macs get on each model`
            : 'What Macs like yours get on each model'}
        </h2>
        <p className="footnote">
          {caveats.source(several)}{' '}
          {data?.hosted.generatedAt
            ? `Updated ${age(data.hosted.generatedAt)}. `
            : ''}
          Times are your local time.
        </p>
      </div>
      {error && (
        <p className="notice" role="alert">
          {error} {data ? 'Showing the last loaded view.' : ''}
        </p>
      )}
      {whole && data?.status === 'ok' && (
        <p className="mly-flag">{caveats.standIn(whole)}</p>
      )}
      {!data ? (
        <p className="muted">{error ? '' : 'Loading Macs like yours…'}</p>
      ) : data.status === 'no-class' ? (
        <p className="empty mly-empty">
          BloomGauge doesn’t know this Mac’s chip and memory yet. This view
          appears once it does.
        </p>
      ) : data.status === 'waiting' ? (
        <p className="empty mly-empty">
          {data.hosted.error === 'not_ready'
            ? 'The network file for Macs like yours isn’t published yet.'
            : 'The network file for Macs like yours couldn’t be downloaded yet.'}{' '}
          BloomGauge tries again every hour
          {data.hosted.nextTry
            ? ` (next at ${timeLabel(data.hosted.nextTry)})`
            : ''}
          .
        </p>
      ) : (
        <>
          {data.hosted.error && data.hosted.ready && (
            <p className="small muted">
              Couldn’t refresh the network file; showing the copy from{' '}
              {age(data.hosted.generatedAt ?? data.hosted.fetchedAt)}.
            </p>
          )}
          <SeveralModels multi={data.multi} label={label} />
          <div className="mly-models" role="group" aria-label="Model">
            {models.map((m) =>
              m.fits ? (
                <button
                  key={m.id}
                  type="button"
                  aria-pressed={m.id === selected?.id}
                  onClick={() => setFocus(m.id)}
                >
                  {label(m.id)}
                  {m.id === data.currentModel && <small>on this Mac</small>}
                </button>
              ) : (
                <span
                  key={m.id}
                  className="mly-nofit"
                  title={whyLabel[m.why ?? ''] ?? undefined}
                >
                  {label(m.id)}
                  <small>doesn’t fit this Mac</small>
                </span>
              ),
            )}
          </div>
          {!data.catalog && (
            <p className="small muted">
              Darkbloom’s model list hasn’t loaded yet, so only models that{' '}
              {classLabel(shownClass)} Macs run are listed.
            </p>
          )}
          {selected ? (
            <ModelDetail
              view={data}
              model={selected}
              name={label(selected.id)}
              paused={paused}
            />
          ) : (
            <p className="empty mly-empty">
              No model in Darkbloom’s list fits this Mac.
            </p>
          )}
        </>
      )}
      <p className="footnote">{caveats.privacy}</p>
    </section>
  );
}

/** Several models (B51): Macs of this Mac's own class offering 2 or more models, in this Mac's
 * group (Gemma in the set or not; 2 vs 3 or more when published). Only for a Mac offering 2 or
 * more; nothing at all when the file has no such rows. */
export function SeveralModels({
  multi,
  label,
}: {
  multi: NetworkView['multi'];
  label: (id: string) => string;
}) {
  const pick = multiRowFor(multi);
  if (!pick) return null;
  const { cell, gemma, row } = pick;
  const lower = multiGemmaLower(multi);
  return (
    <section
      className="mly-multi"
      aria-label="Macs like yours running several models"
    >
      <div className="eyebrow">SEVERAL MODELS</div>
      {row ? (
        <>
          <p className="mly-multi-line">
            {multiSummary(row, label, money, multiSpan(multi))}
          </p>
          <p className="mly-multi-detail">
            {multiDetail(cell, row, label, money, multiSpan(multi))}
          </p>
          <ul className="mly-caveats">
            {row.method === 'loaded' && <li>{caveats.multiLoaded}</li>}
            <li>{caveats.multiGroup}</li>
            <li>{caveats.listPrice}</li>
            {lower && <li>{caveats.multiGemma(lower)}</li>}
          </ul>
        </>
      ) : (
        <p className="mly-multi-detail">{multiNone(cell, gemma)}</p>
      )}
    </section>
  );
}

function ModelDetail({
  view,
  model,
  name,
  paused,
}: {
  view: NetworkView;
  model: NetworkViewModel;
  name: string;
  paused: boolean;
}) {
  const now = view.at,
    start = view.start;
  const cls = model.cls ?? view.cell;
  // This Mac's class has no data yet: the figures are the stand-in class's, $ scaled to this
  // Mac and shown as a range.
  const stand = model.standIn ? (view.standIn ?? null) : null;
  // No Macs of the class have it loaded: its $ would be $0 from Macs that only offer it, so the
  // page says so instead (Andrew, Oct 3). Demand figures still show.
  const noneLoaded = noLoadedMacs(view, model);
  const priced = !!model.priced && !noneLoaded;
  const counted = methodNote(weekMix(view, model));
  const usdText = (v: number | null) => {
    const r = stand ? standInRange(v, stand) : null;
    return r ? `${money(r[0])}–${money(r[1])}` : money(v);
  };
  const pay = payEstimate(model, start, now, undefined, view.payEpoch);
  const zero = zeroShare(start, model.zero, now, undefined, view.payEpoch);
  const comp = competition(model, start, now);
  const demand = demandNow(
    model,
    start,
    now,
    undefined,
    undefined,
    view.payEpoch,
  );
  const bins = payByDemand(model);
  const mine = macCompare(model, start);
  const req = latest(start, model.reqH, now),
    reqMed = latest(start, model.reqMed, now);
  if (!model.publishedHours)
    return (
      <div className="mly-detail">
        <p className="empty mly-empty">
          {stand
            ? `No hour in the last 7 days had at least 3 ${classLabel(stand.cell)} Macs running ${name} alone, so there are no figures for it.`
            : `No hour in the last 7 days had at least 3 ${classLabel(view.cell)} Macs (or 3 ${view.chip} Macs of any memory) running ${name} alone, so there are no figures for it.`}
        </p>
      </div>
    );
  return (
    <div className="mly-detail">
      {model.fallback && cls && (
        <p className="mly-flag">{caveats.fallback(view.cell ?? cls)}</p>
      )}
      {stand?.ownData && (
        <p className="mly-flag">{caveats.standInModel(stand, name)}</p>
      )}
      <div className="mly-stats">
        <div>
          <span>Estimated $ / hour per Mac</span>
          {noneLoaded ? (
            <>
              <strong>—</strong>
              <small>
                {caveats.noneLoaded(stand?.cell ?? cls, !stand)}, so there’s no
                $ estimate. Demand figures still show.
              </small>
            </>
          ) : model.priced ? (
            <>
              <strong>
                {usdText(pay.average)}
                <small> / hr</small>
              </strong>
              <small>
                {averageName(pay.since)}
                {stand
                  ? `, estimated for this Mac from ${classLabel(stand.cell)} Macs`
                  : ''}{' '}
                · last hour {usdText(pay.last)}
                {pay.lastAt ? ` (${hourLabel(pay.lastAt)})` : ''}
              </small>
              {!stand && (
                <small>
                  If one more Mac joined: {money(pay.averageNext)} / hr
                </small>
              )}
              <em>{caveats.listPrice}</em>
            </>
          ) : (
            <>
              <strong>—</strong>
              <small>
                Darkbloom lists no price for this model, so there’s no $
                estimate. Demand figures still show.
              </small>
            </>
          )}
        </div>
        <div>
          <span>Requests per Mac</span>
          <strong>
            {num(req.value, 0)}
            <small> / hr</small>
          </strong>
          <small>
            Average in the last hour, idle Macs counted · median{' '}
            {num(reqMed.value, 0)}
          </small>
        </div>
        <div>
          <span>Chance of no requests in an hour</span>
          <strong>{pct(zero.average)}</strong>
          <small>
            Share of these Macs that got nothing in an hour,{' '}
            {averageName(zero.since)} · last hour {pct(zero.last)}
          </small>
        </div>
        <div>
          <span>Competition</span>
          <strong>{num(comp.classMacs, 0)}</strong>
          <small>
            {classLabel(cls)} Macs run it alone · {num(comp.networkWarm, 0)}{' '}
            warm Macs on the whole network
          </small>
        </div>
        <div>
          <span>Network demand</span>
          <strong>
            now {num(demand.now, 2)}
            <small> per Mac</small>
          </strong>
          <small>
            Usual for this hour: {num(demand.usual, 2)} (7-day median) ·
            requests waiting or running per warm Mac
            {model.pressureNowSource === 'file' && model.pressureNowAt
              ? ` · reading from ${timeLabel(model.pressureNowAt)}`
              : ''}
          </small>
          {demand.spike && <em className="mly-spike">{caveats.spike}</em>}
        </div>
      </div>
      <ul className="mly-caveats">
        {counted && <li>{counted}</li>}
        <li>{caveats.newcomer}</li>
        <li>{isGemma(model.id) ? caveats.gemma : caveats.dedicated}</li>
        <li>{caveats.base}</li>
      </ul>
      <LastDayChart view={view} model={model} priced={priced} />
      {priced && (
        <div className="mly-bins">
          <strong>
            {stand
              ? `At this much demand, ${classLabel(stand.cell)} Macs made about (scaled to this Mac)…`
              : 'At this much demand, Macs like yours made about…'}
          </strong>
          {bins.length ? (
            <div
              className="mly-bins-chart"
              role="img"
              aria-label={bins
                .map((b) => `demand ${b.label}: ${usdText(b.usd)} per hour`)
                .join(', ')}
            >
              <ResponsiveContainer
                width="100%"
                height="100%"
                minWidth={0}
                initialDimension={{ width: 600, height: 180 }}
              >
                <BarChart
                  data={bins}
                  margin={{ top: 8, right: 12, bottom: 4, left: 0 }}
                >
                  <CartesianGrid
                    stroke="var(--c-263642)"
                    strokeDasharray="3 6"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="label"
                    tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                  />
                  <YAxis
                    width={58}
                    tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                    tickFormatter={(v) => money(v)}
                  />
                  <Tooltip
                    cursor={{ fill: 'var(--c-263642)' }}
                    content={({ active: on, payload }) => {
                      const b = on ? payload?.[0]?.payload : null;
                      return b ? (
                        <div className="baseline-tooltip">
                          <strong>Demand {b.label} per Mac</strong>
                          <div>
                            {usdText(b.usd)} / hr · {b.hours} hours
                          </div>
                        </div>
                      ) : null;
                    }}
                  />
                  <Bar
                    dataKey="usd"
                    fill="var(--c-82efb5)"
                    fillOpacity={0.75}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="small muted">
              Shows once a demand level has {MIN_BIN_HOURS} hours of data.
            </p>
          )}
          <p className="footnote">
            Demand is the model’s requests waiting or running per warm Mac on
            the network that hour. Estimate at list price. Levels with fewer
            than {MIN_BIN_HOURS} hours are left out.
          </p>
        </div>
      )}
      {mine && (
        <div className="mly-mine">
          <strong>
            Your Mac earned {ratioLabel(mine.ratio)} the class estimate on{' '}
            {name} ({num(mine.hours, 0)} h)
          </strong>
          <small>
            What this Mac was paid per ready hour, divided by the list-price
            estimate for the other {classLabel(cls)} Macs over the same hours:
            hours BloomGauge recorded itself in which this Mac ran {name} for at
            least 30 minutes (at least {OWN_MIN_HOURS} hours). Worked out on
            this Mac from its own earnings; never sent.
          </small>
        </div>
      )}
      {paused && <p className="small muted">Paused view.</p>}
    </div>
  );
}

/** Last 24 hours against a typical day (the purple band and dashed median), in estimated $ or
 * requests per Mac per hour. Analysis › Demand shows it too (1.63). */
export function LastDayChart({
  view,
  model,
  priced,
  title = 'Last 24 hours',
}: {
  view: NetworkView;
  model: NetworkViewModel;
  /** The model has a $ estimate (else only requests show). */
  priced: boolean;
  title?: string;
}) {
  const [metric, setMetric] = useState<'usd' | 'req'>('usd');
  const now = view.at,
    start = view.start;
  const stand = model.standIn ? (view.standIn ?? null) : null;
  const showUsd = metric === 'usd' && priced;
  const day = lastDay(
    start,
    showUsd ? model.usdH : model.reqH,
    now,
    undefined,
    view.payEpoch,
  );
  const note = typicalNote(day, now, view.payEpoch);
  const active = useScreenActive();
  return (
    <>
      <div className="baseline-chart-heading">
        <strong>{title}</strong>
        <div
          className="research-tabs mly-metric"
          role="group"
          aria-label="Last 24 hours measure"
        >
          {priced && (
            <button
              type="button"
              aria-pressed={metric === 'usd'}
              onClick={() => setMetric('usd')}
            >
              Pay
            </button>
          )}
          <button
            type="button"
            aria-pressed={!showUsd}
            onClick={() => setMetric('req')}
          >
            Requests
          </button>
        </div>
      </div>
      {active ? (
        <div
          className="mly-chart"
          role="img"
          aria-label={`${showUsd ? 'Estimated pay in cents' : 'Requests'} per hour per Mac over the last 24 hours, with the typical day from the last 7 days.`}
        >
          <ResponsiveContainer
            width="100%"
            height="100%"
            minWidth={0}
            initialDimension={{ width: 600, height: 240 }}
          >
            <ComposedChart
              data={day}
              margin={{ top: 10, right: 12, bottom: 4, left: 0 }}
            >
              <CartesianGrid stroke="var(--c-263642)" strokeDasharray="3 6" />
              <XAxis
                dataKey="at"
                tickFormatter={hourLabel}
                tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                minTickGap={24}
              />
              <YAxis
                domain={[0, 'auto']}
                width={58}
                tick={{ fontSize: 11, fill: 'var(--c-9bacb9)' }}
                tickFormatter={(v) =>
                  showUsd ? centsText(v * 100) : num(v, 0)
                }
              />
              <Tooltip
                content={({ active: on, payload }) => {
                  const p = on ? payload?.[0]?.payload : null;
                  if (!p) return null;
                  const f = (v: number | null) =>
                    showUsd
                      ? v == null
                        ? '—'
                        : `${centsText(v * 100)}/h`
                      : `${num(v, 0)} req`;
                  return (
                    <div className="baseline-tooltip">
                      <strong>{hourLabel(p.at)}</strong>
                      <div>This hour: {f(p.value)}</div>
                      <div>
                        Typical: {f(p.median)}
                        {p.band ? ` (${f(p.band[0])}–${f(p.band[1])})` : ''}
                      </div>
                    </div>
                  );
                }}
              />
              <Area
                dataKey="band"
                stroke="none"
                fill="var(--c-ac98ff)"
                fillOpacity={0.18}
                isAnimationActive={false}
                connectNulls={false}
              />
              <Line
                dataKey="median"
                stroke="var(--c-ac98ff)"
                strokeDasharray="4 4"
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
              {/* Each hour is a reading, not a pay verdict: neutral (green = pays well only,
                  polish 1.62). */}
              <Line
                dataKey="value"
                stroke="var(--foreground)"
                strokeWidth={2}
                dot={{ r: 2 }}
                isAnimationActive={false}
                connectNulls={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="notice">Chart hidden while this screen is inactive.</p>
      )}
      <div className="baseline-chart-caption">
        <span>
          <i className="mly-key-line" /> Each hour{'  '}
          <i className="mly-key-band" /> Typical day (median and middle half of
          the last 7 days)
        </span>
        {note && <span>{note}</span>}
        {view.local.used && (
          <span>
            Hours BloomGauge recorded itself use its own readings of the other
            Macs; the rest come from the network file.
          </span>
        )}
        {stand && (
          <span>
            {classLabel(stand.cell)} Macs’ figures; dollars scaled to this Mac’s
            memory speed (real pay can be 0.6–1.7× the line).
          </span>
        )}
      </div>
    </>
  );
}
