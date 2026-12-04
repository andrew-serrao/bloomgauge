'use client';
// Analysis › Network (1.63), the parts Demand had: every model now with its next hour, what
// each model pays, the last 24 hours against a typical day (the purple chart from Macs like
// yours) and when it pays this Mac. Andrew, Oct 19: "i liked seeing historical data to tell
// you when models usually get demand. it had that purple coloring"; "'demand' and 'network'
// should be the same tab".
import type { StepInput } from '@/lib/estimate-source';
import { OtherFigureTag, SourceBarsMark, SourceTag } from './source-tag';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  forecastReading,
  reportStale,
  validEarningsOutlook,
  type EarningsOutlook,
} from '@/lib/earnings-outlook';
import {
  forecastEstimate,
  capacityEstimate,
  nextHourCell,
} from '@/lib/network-estimate';
import { classLabel, noLoadedMacs } from '@/lib/macs-like-yours';
import { distinctLabels } from '@/lib/model-label';
import { bandCentsText, centsText } from '@/lib/model-pay';
import { bandOf, type Expected } from '@/lib/expected-pay';
import {
  busyHourUSD,
  networkLabels,
  priceHeadline,
  weekMove,
  type ModelPrice,
  type NetworkBoard,
} from '@/lib/network-board';
import { priceText } from '@/lib/spot-price';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { LastDayChart, useNetworkView } from './macs-like-yours';
import { useExpectedPay } from './use-expected-pay';
import { type Capacity } from './model-demand';
import { bounds, num, shortModel } from './shared';
import { Segmented } from './lazy-fold';
import { SpotPriceChart } from './spot-price-chart';
import { FactsChip, FactsText, useModelFacts } from './model-facts';
import { factsFor } from '@/lib/network-demand';
import './analysis-demand.css';

const cents = (usd: number) => centsText(usd * 100);
/** A ¢ figure or range as a rate: "≈3.2¢–4.4¢/h", "under 1¢/h"; words stay as they are. */
const perHour = (text: string) =>
  !text.includes('¢')
    ? text
    : text.startsWith('under')
      ? `${text}/h`
      : `≈${text.replace(/^~/, '')}/h`;

/** One model's next hour: this Mac's own one-hour forecast where it has enough hours, else the
 * best other figure (Macs like yours, a starting estimate), named in `from`. `busyTps`: this
 * Mac's output tokens a second in its busiest load band with an hour measured. */
export type NextHour = {
  id: string;
  serving: boolean;
  usd: number | null;
  text: string;
  /** The Next hr cell: one figure with its unit ("≈16¢/h", the middle of a range), so it fits
   * a phone column; `text` keeps the range for the row's details. */
  short: string;
  from: string;
  /** The ladder step that priced it (lib/estimate-source.ts); null: no figure. */
  source?: StepInput | null;
  busyTps: number | null;
  /** The figure is the network's for a model that can't run on this Mac (a small marker). */
  cantRun: boolean;
  /** The next hour as a band, USD an hour (where the middle half of past hours landed), when the
   * source has one: the cell then reads it as a range, "10–24¢". `rough`: too few hours to say. */
  band: { low: number; high: number; rough: boolean } | null;
};

/** The row with its next hour read as a band: the cell, and the details line, say "10–24¢" (the
 * column header says per hour), and a rough band reads plain, not purple. */
export function withBand(row: NextHour, band: NextHour['band']): NextHour {
  if (!band) return row;
  const text = bandCentsText(band.low * 100, band.high * 100);
  return { ...row, band, text, short: text };
}

/** Every model's next hour, from the 30-day earnings outlook; a model in `capacity` that the
 * outlook does not list (this Mac never ran it, so it has no history of its own) reads from its
 * starting curve at the load the table shows, the same chain as a listed model without a forecast. */
export function useNextHour(paused: boolean, capacity: Capacity[] = []) {
  const [data, setData] = useState<EarningsOutlook | null>(null),
    [error, setError] = useState('');
  const [clock, setClock] = useState(() => Date.now() / 1000);
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible || (paused && data)) return;
    return startChartPolling({
      load: async (signal) => {
        const { start, end } = bounds({ preset: '30d' });
        const res = await fetch(
          `/api/optimizer/earnings-outlook?from=${start}&to=${end}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('Next hour could not be refreshed. Retrying.');
        const value: unknown = await res.json();
        if (!validEarningsOutlook(value))
          throw Error('Next hour returned incomplete data. Retrying.');
        return value;
      },
      onValue: (value) => {
        setClock(Date.now() / 1000);
        setData(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: 30000,
      repeat: !paused,
    });
  }, [active, visible, paused]);
  const now = clock,
    stale = !!error || (!!data && reportStale(data, now));
  const listed = new Set(data?.models.map((m) => m.model));
  const unlisted = data ? capacity.filter((c) => !listed.has(c.id)) : [];
  const { data: network } = useNetworkView(
    !!data?.models.some((m) => forecastReading(m, now, stale).rate == null) ||
      unlisted.length > 0,
    paused,
  );
  // The expected pay (native/expected_pay.py) is every row's figure (Andrew, Oct 27: retire the
  // curve); the chain below only says a model can't run here.
  const expected = useExpectedPay([
    ...(data?.models ?? []).map((m) => m.model),
    ...unlisted.map((c) => c.id),
  ]);
  const rows = new Map<string, NextHour>();
  for (const m of data?.models ?? []) {
    const own = forecastReading(m, now, stale).rate;
    const e =
      own == null
        ? forecastEstimate(m, network, now, stale, undefined, undefined, true)
        : null;
    const speeds = m.bands
      .filter((b) => b.hours >= 1 && b.tokensPerSecond != null)
      .map((b) => b.tokensPerSecond as number);
    const none = e?.noPay === 'no-fit' || e?.cantRun ? 'Can’t run' : '—';
    const u = forecastReading(m, now, stale).forecast?.uncertainty;
    const range = e?.pay?.range;
    const cell = nextHourCell(own, e, cents, none);
    rows.set(
      m.model,
      withBand(
        {
          id: m.model,
          serving: m.serving,
          usd: own ?? e?.pay?.usd ?? null,
          ...cell,
          busyTps: speeds.length ? Math.max(...speeds) : null,
          cantRun: !!e?.cantRun && !!e.pay,
          band: null,
        },
        own != null && u && u.lower != null && u.upper != null
          ? { low: u.lower, high: u.upper, rough: false }
          : own == null && range
            ? {
                low: range[0],
                high: range[1],
                rough: cell.from === 'other Macs (rough)',
              }
            : null,
      ),
    );
  }
  for (const c of unlisted) {
    const e = capacityEstimate(c, network, now, stale);
    if (!e) continue;
    const cell = nextHourCell(
      null,
      e,
      cents,
      e.noPay === 'no-fit' || e.cantRun ? 'Can’t run' : '—',
    );
    rows.set(
      c.id,
      withBand(
        {
          id: c.id,
          serving: false,
          usd: e.pay?.usd ?? null,
          ...cell,
          busyTps: null,
          cantRun: !!e.cantRun && !!e.pay,
          band: null,
        },
        e.pay?.range
          ? {
              low: e.pay.range[0],
              high: e.pay.range[1],
              rough: cell.from === 'other Macs (rough)',
            }
          : null,
      ),
    );
  }
  for (const [id, row] of rows) rows.set(id, onExpected(row, expected));
  return { rows, loaded: !!data, error };
}

/** A row read from the expected pay: its range, where it comes from; without one (not heard yet,
 * or nothing to stand on) no figure, never the curve's or a starting estimate's. A model that
 * can't run here keeps saying so. */
export function onExpected(
  row: NextHour,
  expected: ReadonlyMap<string, Expected> | null,
): NextHour {
  const e = expected?.get(row.id);
  if (!e) {
    const none = row.short === 'Can’t run' ? row.short : '—';
    return { ...row, usd: null, text: none, short: none, from: '', source: null, band: null };
  }
  return withBand(
    {
      ...row,
      usd: e.usdPerHour,
      cantRun: row.cantRun || row.short === 'Can’t run',
      source: e,
      from:
        e.tier === 'own'
          ? 'your Mac'
          : e.tier === 'class'
            ? 'Macs like yours'
            : 'other Macs (rough)',
    },
    { low: e.low, high: e.high, rough: bandOf(e).rough },
  );
}

/** Rows shown before "Show all" (redesign pass 2: Network about half as long). */
const MODELS_SHOWN = 5;
/** What each model pays: the best-paying rows before "Show all". */
const PRICES_SHOWN = 5;

/** Every model, now (Darkbloom's console Model capacity, with this app's Load and next hour):
 * where the work is, one row a model, busiest first. A row opens on its requests, speed, price
 * and where its next hour comes from. */
export function ModelsNow({
  models,
  next,
  prices,
  label,
  error,
}: {
  models: Capacity[];
  next: Map<string, NextHour>;
  prices: Map<string, ModelPrice>;
  label: (id: string) => string;
  error: string;
}) {
  const [all, setAll] = useState(false);
  const rows = [...models].sort(
    (a, b) =>
      b.active_requests +
        b.queued_requests -
        (a.active_requests + a.queued_requests) ||
      b.warm_providers - a.warm_providers,
  );
  const shown = all ? rows : rows.slice(0, MODELS_SHOWN);
  // The bar follows the Macs column (the 1.62 review measured it against "share of Macs"):
  // Macs serving the model, against the model most Macs serve.
  const most = Math.max(0, ...rows.map((m) => m.warm_providers));
  // The Next hr column only once some model has a forecast (a new Mac has none for days).
  const hasNext = rows.some((m) => next.get(m.id)?.text);
  return (
    <section className="panel models-now" aria-label="Every model, now">
      <div className="panel-heading">
        <div>
          <h2>Where the work is</h2>
        </div>
      </div>
      <p className="footnote models-now-note">
        Load: requests per Mac serving it. Bar: how many Macs serve it.
      </p>
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {!rows.length ? (
        <p className="muted">{error ? '' : 'Loading models…'}</p>
      ) : (
        <div
          className={hasNext ? 'models-now-list' : 'models-now-list no-next'}
          role="list"
        >
          <div className="models-now-row models-now-head" aria-hidden="true">
            <span>Model</span>
            <span>Load</span>
            <span>Macs</span>
            {hasNext && <span>Next hr</span>}
          </div>
          {shown.map((m) => {
            const n = next.get(m.id),
              p = prices.get(m.id),
              // Load now: requests (running and waiting) per Mac taking work (lib/glossary).
              load = m.warm_providers
                ? (m.active_requests + m.queued_requests) / m.warm_providers
                : null;
            const share = most ? m.warm_providers / most : 0;
            return (
              <details key={m.id} className="models-now-item" role="listitem">
                <summary className="models-now-row">
                  <span className="models-now-name">
                    {label(m.id)}
                    {n?.serving && <small>Yours</small>}
                    {n?.cantRun && (
                      <small className="cant-run">Can’t run</small>
                    )}
                    <i aria-hidden="true">
                      <b style={{ width: `${Math.round(share * 100)}%` }} />
                    </i>
                  </span>
                  <span>{load == null ? '—' : num(load, 2)}</span>
                  <span>{num(m.warm_providers)}</span>
                  {/* A forecast: purple, as typical and forecast read everywhere; a rough one plain. */}
                  {hasNext && (
                    <span
                      className={
                        n?.band
                          ? n.band.rough
                            ? undefined
                            : 'models-now-next'
                          : n?.short.startsWith('≈')
                            ? 'models-now-next'
                            : undefined
                      }
                    >
                      {n?.short ?? '—'}
                      {n?.source && <SourceBarsMark source={n.source} />}
                    </span>
                  )}
                </summary>
                <dl className="models-now-detail">
                  <div>
                    <dt>Running · waiting</dt>
                    <dd>
                      {num(m.active_requests)} · {num(m.queued_requests)}
                    </dd>
                  </div>
                  <div>
                    <dt>Macs serving it</dt>
                    <dd>
                      {num(m.warm_providers)} of {num(m.routable_providers)}
                    </dd>
                  </div>
                  <div>
                    <dt>Capacity</dt>
                    <dd>{num(m.aggregate_tps)} network tokens/s</dd>
                  </div>
                  <div>
                    <dt>Pays per 1M</dt>
                    <dd>
                      {p
                        ? `${priceText(p.outputUSDPerMillion)} out · ${priceText(p.inputUSDPerMillion)} in`
                        : 'Not listed'}
                    </dd>
                  </div>
                  {n?.from && (
                    <div>
                      <dt>Next hour</dt>
                      <dd>
                        {n.band ? `${n.text}/h` : perHour(n.text)}{' '}
                        {n.source ? (
                          <SourceTag source={n.source} title={`${label(m.id)} · ${n.text}/h`} />
                        ) : (
                          `, from ${n.from}`
                        )}
                      </dd>
                    </div>
                  )}
                </dl>
              </details>
            );
          })}
          {rows.length > MODELS_SHOWN && (
            <button
              type="button"
              className="text-link models-now-more"
              onClick={() => setAll((v) => !v)}
            >
              {all
                ? `Show the busiest ${MODELS_SHOWN}`
                : `Show all ${rows.length} models`}
            </button>
          )}
        </div>
      )}
    </section>
  );
}

/** What each model pays (Andrew, Oct 19: the one-model price chart was "useless"): what a busy
 * hour on this Mac comes to at each model's price (the view it opens on, once this Mac has
 * served a listed model for an hour; the 1.62 review read the price per word as pay), or every
 * listed model's price per 1M tokens, highest output first. Either way the answer points at
 * Models for what this Mac earns per hour. A row opens on its price over the last 7 days. */
export function ModelPrices({
  board,
  next,
  ready,
  serving,
  label,
  paused,
  error,
  bare = false,
}: {
  board: NetworkBoard | null;
  next: Map<string, NextHour>;
  /** The next hour readings (and with them this Mac's speeds) have loaded. */
  ready: boolean;
  /** Inside a fold that names it: no title of its own, and the fold carries #price. */
  bare?: boolean;
  serving: string | null;
  label: (id: string) => string;
  paused: boolean;
  error: string;
}) {
  const [picked, setMode] = useState<'token' | 'hour' | null>(null),
    [open, setOpen] = useState<string | null>(null),
    [all, setAll] = useState(false);
  const active = useScreenActive(),
    visible = usePageVisible();
  const { navigate } = useAppNavigation();
  // Darkbloom's label beside each model (1.64): a fact about the last day, not a pay promise.
  const facts = useModelFacts(paused);
  const models = board?.prices.models ?? [];
  const hours = models
    .map((m) => ({
      m,
      usd: busyHourUSD(next.get(m.model)?.busyTps, m.outputUSDPerMillion),
    }))
    .filter((r): r is { m: ModelPrice; usd: number } => r.usd != null)
    .sort((a, b) => b.usd - a.usd);
  // Per hour here first; per token while this Mac has no hour on a listed model.
  const mode = picked ?? (hours.length || !ready ? 'hour' : 'token');
  const top =
    mode === 'token'
      ? Math.max(0, ...models.map((m) => m.outputUSDPerMillion))
      : Math.max(0, ...hours.map((h) => h.usd));
  const headline =
    mode === 'token'
      ? priceHeadline(models, serving, label)
      : 'This Mac’s output an hour at its fastest measured speed, at each model’s price.';
  // The best-paying rows first; the rest one tap away.
  const more = (count: number) =>
    count > PRICES_SHOWN && (
      <button
        type="button"
        className="text-link models-now-more"
        aria-expanded={all}
        onClick={() => setAll((v) => !v)}
      >
        {all ? `Show the top ${PRICES_SHOWN}` : `Show all ${count} models`}
      </button>
    );
  const row = (m: ModelPrice, value: number, cells: ReactNode) => (
    <li key={m.model}>
      <button
        type="button"
        className="model-prices-row"
        aria-expanded={open === m.model}
        onClick={() => setOpen((v) => (v === m.model ? null : m.model))}
      >
        <span className="model-prices-name">
          {label(m.model)}
          {m.model === serving && <small>Yours</small>}
          <FactsChip facts={factsFor(facts, m.model)} />
          <i aria-hidden="true">
            <b style={{ width: `${top ? (value / top) * 100 : 0}%` }} />
          </i>
        </span>
        {cells}
      </button>
      {open === m.model && <FactsText facts={factsFor(facts, m.model)} />}
      {open === m.model && (
        <SpotPriceChart
          model={m.model}
          active={active && visible}
          paused={paused}
        />
      )}
    </li>
  );
  return (
    <section
      // Folded on Network (pass 3), the fold row carries #price; one #price on the page.
      id={bare ? undefined : 'price'}
      className="panel model-prices"
      aria-label="What each model pays"
    >
      <div className="panel-heading">
        <div>
          {!bare && <h2>What each model pays</h2>}
          <p className="model-prices-answer">
            {headline && `${headline} `}
            {mode === 'token'
              ? 'What your Mac earns per hour is on '
              : 'What it earns at today’s demand is on '}
            <button
              type="button"
              className="model-prices-link"
              onClick={() => navigate('history')}
            >
              Models ›
            </button>
          </p>
        </div>
      </div>
      <Segmented
        label="Price shown"
        value={mode}
        onChange={setMode}
        options={[
          { value: 'hour', label: 'Max per hour here' },
          { value: 'token', label: 'Per 1M tokens' },
        ]}
      />
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {!board ? (
        <p className="muted">{error ? '' : 'Loading prices…'}</p>
      ) : !models.length ? (
        <p className="empty">Darkbloom’s price list hasn’t loaded yet.</p>
      ) : mode === 'token' ? (
        <>
          <div
            className="model-prices-row model-prices-head"
            aria-hidden="true"
          >
            <span>Model</span>
            <span>Output</span>
            <span>Input</span>
          </div>
          <ul className="model-prices-list">
            {(all ? models : models.slice(0, PRICES_SHOWN)).map((m) => {
              const move = weekMove(m);
              return row(
                m,
                m.outputUSDPerMillion,
                <>
                  <span>
                    {priceText(m.outputUSDPerMillion)}
                    {move && (
                      <em
                        className={move}
                        title={`${priceText(m.weekAgo!.outputUSDPerMillion)} a week ago`}
                      >
                        {move === 'up' ? '↑' : '↓'}
                      </em>
                    )}
                  </span>
                  <span>{priceText(m.inputUSDPerMillion)}</span>
                </>,
              );
            })}
          </ul>
          {more(models.length)}
          <p className="footnote">
            USD per 1M tokens written (output) and read (input). ↑↓ changed in
            the last 7 days.
          </p>
        </>
      ) : !hours.length ? (
        <p className={ready ? 'empty' : 'muted'}>
          {ready
            ? 'Shows once this Mac has served a listed model for an hour.'
            : 'Loading…'}
        </p>
      ) : (
        <>
          <div
            className="model-prices-row model-prices-head"
            aria-hidden="true"
          >
            <span>Model</span>
            <span>Per hour</span>
            <span>tok/s</span>
          </div>
          <ul className="model-prices-list">
            {(all ? hours : hours.slice(0, PRICES_SHOWN)).map(({ m, usd }) =>
              row(
                m,
                usd,
                <>
                  <span>{cents(usd)}/h</span>
                  <span>{num(next.get(m.model)?.busyTps, 0)}</span>
                </>,
              ),
            )}
          </ul>
          {more(hours.length)}
          <p className="footnote">
            <OtherFigureTag kind="speed" title="Max per hour here" />{' '}
            Your Mac’s fastest measured output speed on each model (its best
            load level with an hour served), at today’s output price. Not a cap:
            real hours can pay more or less. Input isn’t counted, so it can read
            below Models; models it hasn’t run aren’t listed.
          </p>
        </>
      )}
    </section>
  );
}

/** The last 24 hours against a typical day for one model on Macs like yours: the picked
 * model, else the one this Mac serves. */
export function DemandDay({
  model,
  paused,
}: {
  model: string;
  paused: boolean;
}) {
  const { data, error } = useNetworkView(true, paused);
  // The model this Mac serves by the app's one short name (lib/network-board networkLabels).
  const label = useMemo(() => {
    const ids = (data?.models ?? []).map((m) => m.id);
    return networkLabels(data?.currentModel ?? null, shortModel, (id) =>
      distinctLabels(ids, shortModel)(id),
    );
  }, [data]);
  const fitting = (data?.models ?? []).filter((m) => m.fits);
  const shown =
    fitting.find((m) => m.id === model) ??
    fitting.find((m) => m.id === data?.currentModel) ??
    fitting[0];
  const stand = data?.standIn && !data.standIn.ownData ? data.standIn : null;
  const macs = stand ? `${classLabel(stand.cell)} Macs` : 'Macs like yours';
  return (
    <section className="panel demand-day" aria-label="Last 24 hours">
      {error && (
        <p className="notice" role="alert">
          {error} {data ? 'Showing the last loaded view.' : ''}
        </p>
      )}
      {!data ? (
        <>
          <h2>Last 24 hours vs a typical day</h2>
          <p className="muted">{error ? '' : 'Loading…'}</p>
        </>
      ) : data.status !== 'ok' || !shown ? (
        <>
          <h2>Last 24 hours vs a typical day</h2>
          <p className="empty">
            {data.status === 'no-class'
              ? 'Shows once BloomGauge knows this Mac’s chip and memory.'
              : data.status === 'waiting'
                ? 'Shows once the network file for Macs like yours downloads. BloomGauge tries every hour.'
                : 'No model in Darkbloom’s list fits this Mac.'}
          </p>
        </>
      ) : !shown.publishedHours ? (
        <>
          <h2>Last 24 hours vs a typical day</h2>
          <p className="empty">
            Too few {macs} ran {label(shown.id)} alone in the last 7 days to
            draw it.
          </p>
        </>
      ) : (
        <>
          <LastDayChart
            title="Last 24 hours vs a typical day"
            view={data}
            model={shown}
            priced={!!shown.priced && !noLoadedMacs(data, shown)}
          />
          <p className="footnote">
            {label(shown.id)} on {macs}, per Mac.
            {model && shown.id !== model
              ? ` No figures for ${shortModel(model)}, so this is the model this Mac serves.`
              : ''}
          </p>
        </>
      )}
    </section>
  );
}

type Slot = {
  weekend: boolean;
  hour: number;
  hours: number;
  usdPerHour: number;
};
const slotHours = [0, 4, 8, 12, 16, 20];

/** When it pays you (Analysis › Models, folded): this Mac's pay per hour serving by local time,
 * the picked model or every model weighted by the hours measured. */
export function WhenItPays({
  slots,
  model,
  period,
  ready,
}: {
  /** Each model's time slots in the period (one entry when a model is picked). */
  slots: Slot[][];
  model: string | null;
  /** The Models page's Period, which this card follows. */
  period: string;
  ready: boolean;
}) {
  const cell = (weekend: boolean, hour: number) => {
    const all = slots
      .map((s) => s.find((x) => x.weekend === weekend && x.hour === hour))
      .filter((x): x is Slot => !!x && x.hours > 0);
    const hours = all.reduce((n, x) => n + x.hours, 0);
    return hours
      ? {
          hours,
          usd: all.reduce((n, x) => n + x.usdPerHour * x.hours, 0) / hours,
        }
      : null;
  };
  return (
    <section className="panel demand-pays">
      <p className="footnote">
        {!ready
          ? 'Loading the selected period.'
          : `Pay per hour serving by local time, and the hours behind it: ${model ?? 'all models'}, ${period}.`}
      </p>
      {/* Time of day down the side, weekday and weekend across: fits a phone without
          scrolling sideways (spec §2.8). */}
      <table className="demand-pays-table">
        <thead>
          <tr>
            <th scope="col">
              <span className="sr-only">Time of day</span>
            </th>
            <th scope="col">Weekday</th>
            <th scope="col">Weekend</th>
          </tr>
        </thead>
        <tbody>
          {slotHours.map((hour) => (
            <tr key={hour}>
              <th scope="row">
                {String(hour).padStart(2, '0')}:00–
                {String(hour + 4).padStart(2, '0')}:00
              </th>
              {[false, true].map((weekend) => {
                const c = ready ? cell(weekend, hour) : null;
                return (
                  <td
                    key={String(weekend)}
                    className={c && c.hours >= 1 ? 'measured' : undefined}
                  >
                    {c ? `${centsText(c.usd * 100)}/h` : '—'}
                    <small>
                      {c
                        ? `${num(c.hours, 1)} h`
                        : ready
                          ? 'No hours yet'
                          : 'Not loaded'}
                    </small>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
