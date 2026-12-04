'use client';
import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { readStatusJSON } from '@/lib/connection-status';
import { sharedGet } from '@/lib/shared-get';
import {
  MAX_COLUMNS,
  bandName,
  buildTable,
  candidateIds,
  cellLabel,
  chartPlan,
  chipName,
  columnNames,
  detailText,
  explainText,
  headText,
  hoursShort,
  ownSpan,
  ownStart,
  ownAxis,
  ownLevels,
  ownRows,
  pickColumns,
  levelWords,
  readAt,
  shownRows,
  tokenPriced,
  tokenRows,
  WORTH_AXIS,
  readOwnReport,
  shown,
  sourceText,
  payText,
  usualText,
  weightOf,
  type Axis,
  type Basis,
  type CompareTable,
  type OwnReport,
  type TableCell,
} from '@/lib/analysis-compare';
import {
  distinctLabels,
  modelLabel,
  rememberModelNames,
} from '@/lib/model-label';
import { modelColor, modelDash } from '@/lib/model-earnings';
import { readZonesView } from '@/lib/pay-zones';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { useNetworkView } from './macs-like-yours';
import { useExpectedPay } from './use-expected-pay';
import { OtherFigureTag, SourceBarsMark, SourceTag } from './source-tag';
import { bounds, type Range } from './shared';
import './analysis-compare.css';

const ZONES_TIMEOUT_MS = 25000;
const OWN_RANGE: Range = { preset: '30d' };
const OWN_TIMEOUT_MS = 45000;
// v3 (Oct 20): Your Mac is the default once this Mac has a curve for any model, so an earlier
// pick under the old default does not hold it on Macs like yours.
// v4 (Oct 28): Macs like yours became the default, so an older pick is not kept.
const BASIS_KEY = 'bloom.analysis-compare.basis.v4';
const NO_LEVELS = { now: () => null, usual: () => null };
const MODELS_KEY = 'bloom.analysis-compare.models';

// What the viewer picked is a convenience kept in this browser, never needed to render.
const remembered = (key: string): string | null => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const remember = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* A remembered choice is a convenience. */
  }
};
function rememberedModels(): string[] | null {
  try {
    const value: unknown = JSON.parse(remembered(MODELS_KEY) ?? 'null');
    return Array.isArray(value)
      ? value
          .filter((id): id is string => typeof id === 'string' && !!id)
          .slice(0, MAX_COLUMNS)
      : null;
  } catch {
    return null;
  }
}

/** The class rows the Model demand tile reads (GET /api/optimizer?view=zones), polled while
 * this view is showing. */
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
      intervalMs: 60000,
      timeoutMs: ZONES_TIMEOUT_MS + 5000,
      retryMs: 10000,
      repeat: !paused,
    });
  }, [enabled, active, pageVisible, paused]);
  return { view, error };
}

/** This Mac's own bands for every model (GET /api/optimizer/baselines?view=compare). */
function useOwnReport(enabled: boolean, paused: boolean, rangeKey: string) {
  const [report, setReport] = useState<OwnReport | null>(null);
  const [error, setError] = useState('');
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const { start, end } = bounds(JSON.parse(rangeKey) as Range);
        // Pay before Darkbloom's Oct 25 spam fix is another market: it never sets a band.
        const res = await fetch(
          `/api/optimizer/baselines?view=compare&from=${Math.floor(ownStart(start))}&to=${Math.floor(end)}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok)
          throw Error('This Mac’s numbers could not be loaded. Retrying.');
        const value = readOwnReport(await res.json());
        if (!value)
          throw Error('This Mac’s numbers came back incomplete. Retrying.');
        return value;
      },
      onValue: (value) => {
        setReport(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: 5 * 60000,
      timeoutMs: OWN_TIMEOUT_MS,
      repeat: !paused,
      issueContext: 'unknown',
    });
    // The range comes as its key: a new object for the same period reads nothing new.
  }, [enabled, active, pageVisible, paused, rangeKey]);
  return { report, error };
}

/** A short line of the model's colour, dashed where the chart dashes it. `look`: the colour and dash
 * of a chart that colours its lines another way (Over time's series colours). */
export function Swatch({
  id,
  look,
}: {
  id: string;
  look?: { color: string; dash?: string } | null;
}) {
  return (
    <svg
      className="analysis-compare-swatch"
      viewBox="0 0 18 4"
      aria-hidden="true"
      focusable="false"
    >
      <line
        x1="1.5"
        x2="16.5"
        y1="2"
        y2="2"
        strokeWidth="3"
        strokeLinecap="round"
        strokeDasharray={look ? look.dash : modelDash(id)}
        style={{ stroke: look?.color ?? modelColor(id) }}
      />
    </svg>
  );
}

function Cell({
  tc,
  name,
  basis,
  axis,
  open,
  onSelect,
}: {
  tc: TableCell;
  name: string;
  basis: Basis;
  axis: Axis;
  open: boolean;
  onSelect: (key: string) => void;
}) {
  const { cell } = tc;
  const kind =
    tc.row === 'usual'
      ? 'usual'
      : tc.best
        ? 'best'
        : tc.estimate !== null
          ? 'estimate'
          : shown(cell)
            ? cell.filled
              ? 'rough filled'
              : cell.kind
            : 'dash';
  const text =
    tc.row === 'usual'
      ? tc.usual
        ? usualText(tc.usual, axis)
        : '–'
      : tc.estimate !== null
        ? `~${payText(tc.estimate)}/h`
        : shown(cell)
          ? `${cell.filled ? '≈' : ''}${payText(cell.usd)}/h`
          : '–';
  return (
    <td className={`cell ${kind}`}>
      <button
        type="button"
        aria-pressed={open}
        aria-label={cellLabel(name, tc, basis, axis)}
        onClick={() => onSelect(tc.key)}
      >
        {text}
        {tc.row === 'now' && tc.estimate !== null && tc.expected && (
          <SourceBarsMark source={tc.expected} />
        )}
        {tc.row === 'now' && tc.load !== null && (
          <small>{levelWords(axis, tc.load)}</small>
        )}
        {/* Andrew, Oct 20: make it obvious when a number rests on little data. */}
        {tc.row !== 'now' &&
          tc.estimate === null &&
          shown(cell) &&
          cell.kind === 'rough' && (
            <small>
              {cell.filled ? 'estimate' : hoursShort(cell.count, basis)}
            </small>
          )}
      </button>
    </td>
  );
}

/** The chart under the graph: a full step per firm load band, and each model's fitted curve
 * dotted across every load (Andrew, Oct 18). Pointing at it reads every model at that load:
 * SVG titles never showed in the Mac app's web view. */
function CompareChart({
  table,
  names,
  basis,
}: {
  table: CompareTable;
  names: Record<string, string>;
  basis: Basis;
}) {
  const plan = useMemo(() => chartPlan(table), [table]);
  // The pointed-at spot on the bar's scale, 0 to 1; null: nothing pointed at.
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
    L = 54,
    R = 12,
    T = 10,
    H = W < 480 ? 200 : 240,
    plotW = W - L - R;
  const x = (f: number) => L + f * plotW;
  const point = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    if (!box.width) return;
    const f = (((e.clientX - box.left) / box.width) * W - L) / plotW;
    setAt(f < 0 || f > 1 ? null : f);
  };
  const { axis } = table;
  const worth = axis.kind === 'worth';
  const atLoad = at === null ? null : axis.at(at);
  const readings = atLoad === null ? [] : readAt(table, [], atLoad);
  const y = (f: number) => T + H - f * H;
  const star = (id: string) =>
    basis === 'pool' && table.borrowed.has(id) ? '*' : '';
  return (
    <div ref={host} className="analysis-compare-chart">
      {!plan.empty && (
        <>
          <ul className="analysis-compare-key">
            {table.ids.map((id) => (
              <li key={id}>
                <Swatch id={id} />
                {names[id]}
                {star(id)}
              </li>
            ))}
          </ul>
          <figure
            aria-label={`Pay per hour serving against ${worth ? 'demand' : 'load'} for ${table.ids
              .map((id) => names[id])
              .join(', ')}`}
          >
            <svg
              viewBox={`0 0 ${W} ${T + H + 36}`}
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
                    y1={y(tick / plan.yMax)}
                    y2={y(tick / plan.yMax)}
                  />
                  <text
                    className="tick"
                    x={L - 8}
                    y={y(tick / plan.yMax) + 4}
                    textAnchor="end"
                  >
                    {tick === 0 ? '0' : `${Number((tick * 100).toFixed(2))}¢`}
                  </text>
                </Fragment>
              ))}
              {plan.xTicks.map((t) => (
                <text
                  key={t.load}
                  className="tick"
                  x={x(t.x)}
                  y={T + H + 17}
                  textAnchor="middle"
                >
                  {worth ? (t.load ? axis.text(t.load) : '0') : t.load}
                </text>
              ))}
              <text
                className="tick"
                x={L + plotW / 2}
                y={T + H + 33}
                textAnchor="middle"
              >
                {worth ? 'Demand per Mac (¢/h)' : 'Load'}
              </text>
              {plan.joins.map((j) => (
                <line
                  key={`${j.model}:${j.x}`}
                  className="join"
                  x1={x(j.x)}
                  x2={x(j.x)}
                  y1={y(j.y0)}
                  y2={y(j.y1)}
                  style={{ stroke: modelColor(table.ids[j.model]) }}
                />
              ))}
              {plan.curves.map((c) => {
                const id = table.ids[c.model];
                return (
                  <path
                    key={`c${c.model}`}
                    className="curve"
                    d={c.points
                      .map(([fx, fy], k) => `${k ? 'L' : 'M'}${x(fx)},${y(fy)}`)
                      .join(' ')}
                    style={{ stroke: modelColor(id) }}
                  />
                );
              })}
              {plan.steps.map((s) => {
                const id = table.ids[s.model];
                return (
                  <line
                    key={`${s.model}:${s.bin}`}
                    className="step"
                    x1={x(s.x0) + 1}
                    x2={x(s.x1) - 1}
                    y1={y(s.y)}
                    y2={y(s.y)}
                    strokeDasharray={modelDash(id)}
                    style={{ stroke: modelColor(id) }}
                  />
                );
              })}
              {plan.rings.map((r) => {
                const id = table.ids[r.model];
                return (
                  <Fragment key={r.model}>
                    <circle
                      className="ring"
                      cx={x(r.x)}
                      cy={y(r.y)}
                      r="5.5"
                      style={{ stroke: modelColor(id) }}
                    />
                    {/* Above the top: pinned there, its value beside it. */}
                    {r.above && (
                      <text className="tick" x={x(r.x) + 10} y={y(r.y) + 4}>
                        {`${payText(r.usd)} ↑`}
                      </text>
                    )}
                  </Fragment>
                );
              })}
              {at !== null && (
                <line
                  className="cursor"
                  x1={x(at)}
                  x2={x(at)}
                  y1={T}
                  y2={T + H}
                />
              )}
            </svg>
          </figure>
          <output className="analysis-compare-readout" aria-live="polite">
            {atLoad === null ? (
              `Touch or point at the chart to read each model at a ${worth ? 'demand' : 'load'}.`
            ) : (
              <>
                <strong>
                  {worth ? 'Demand' : 'Load'} {axis.text(atLoad)}
                </strong>
                <OtherFigureTag kind="curve" />
                {readings
                  .slice()
                  .sort((p, q) => q.usd - p.usd)
                  .map((r) => (
                    <span key={r.model}>
                      <Swatch id={r.model} />
                      {names[r.model]} {r.measured ? '' : '~'}
                      {payText(r.usd)}/h
                    </span>
                  ))}
              </>
            )}
          </output>
          <p className="analysis-compare-note">
            Solid lines are measured. The ring is right now: each model’s
            expected pay for the next hour.
          </p>
        </>
      )}
    </div>
  );
}

/** Analysis > Demand & earnings, below the paid-$/hour graph (the page Compare by load, 1.61, joined):
 * which model pays most at which load, as a chart and a table. */
export function AnalysisCompare({
  enabled,
  paused,
  focus,
  only,
  range = OWN_RANGE,
}: {
  /** The view is showing: the numbers are fetched only then. */
  enabled: boolean;
  paused: boolean;
  /** One model's page (Analysis, a model tapped): its column alone, on either basis. */
  only?: string;
  /** Analysis' period, for Your Mac (1.63: one period for the page); 30 days when left out. */
  range?: Range;
  /** A link from another screen asked for this model (lib/analysis-intent.ts): its column is
   * marked in the table. The page opens at the top, on the graph, as the link's name says: the
   * graph loads after the click and moves the table, so a scroll to it would land wrong. */
  focus?: { model: string | null; seq: number } | null;
}) {
  // The viewer's pick, kept in this browser; null: none yet, so defaultBasis decides.
  const [pickedBasis, setPickedBasis] = useState<Basis | null>(() => {
    const r = remembered(BASIS_KEY);
    return r === 'own' || r === 'pool' ? r : null;
  });
  const [picked, setPicked] = useState<string[] | null>(rememberedModels);
  const [asked, setAsked] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  const zones = useZones(enabled, paused);
  // Until the zones arrive nothing draws on either basis, so the default never flickers.
  // Macs like yours is the default once the site's token-priced rows arrive: it fills in from
  // every Mac of the class, faster than this Mac alone (Andrew, Oct 28). Until then, Your Mac.
  const priced = tokenPriced(zones.view?.classZones);
  const basis: Basis =
    pickedBasis ??
    (priced || !zones.view ? 'pool' : 'own');
  const network = useNetworkView(enabled, paused);
  const own = useOwnReport(
    enabled && basis === 'own',
    paused,
    JSON.stringify(range),
  );

  // A link from another screen asks for a model: noted once per request (adjusting state
  // while rendering, as React's docs describe, not in an effect).
  const [handled, setHandled] = useState(-1);
  if (focus && focus.seq !== handled) {
    setHandled(focus.seq);
    setAsked(focus.model);
    setOpen(null);
  }
  // "Right now" ages out on its own if the numbers stop arriving.
  useEffect(() => {
    if (!enabled) return;
    const read = () => setNow(Math.floor(Date.now() / 1000));
    const first = setTimeout(read, 0);
    const id = setInterval(read, 60000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [enabled]);

  const view = zones.view;
  const pool = useMemo(
    () => tokenRows(view?.classZones, view?.cell),
    [view, priced],
  );
  const mine = useMemo(() => ownRows(own.report), [own.report]);
  const net = network.data;
  const candidates = useMemo(
    () => candidateIds({ pool, own: mine, view: net }),
    [pool, mine, net],
  );
  const serving = useMemo(
    () => [
      ...(net?.currentModels ?? []),
      ...(net?.currentModel ? [net.currentModel] : []),
      ...(view?.currentModel ? [view.currentModel] : []),
    ],
    [net, view],
  );
  const rows = basis === 'own' ? mine : pool;
  const ids = useMemo(
    () =>
      only
        ? [only]
        : pickColumns({
            candidates,
            weight: (id) => weightOf(rows.get(id)),
            serving,
            saved: picked,
            focus: asked,
            has: (id) => rows.has(id),
          }),
    [only, candidates, rows, serving, picked, asked],
  );
  // One name per model everywhere: Darkbloom's catalog name once the view brought it.
  const label = useMemo(() => {
    rememberModelNames(view?.names);
    return distinctLabels(candidates);
  }, [candidates, view?.names]);
  // The columns by each model's one name, as Models' table above writes it.
  const names = useMemo(() => {
    rememberModelNames(view?.names);
    return columnNames(ids, modelLabel);
  }, [ids, view?.names]);
  // Right now is each model's expected pay for the next hour (native/expected_pay.py), the one
  // figure every screen shows; the load bands below stay what this Mac or its class measured.
  const expectedPay = useExpectedPay(enabled ? ids : []);
  const expected = useMemo(
    () => ids.map((id) => expectedPay?.get(id) ?? null),
    [ids, expectedPay],
  );
  // `now` moves a minute at a time, so "right now" ages out when the numbers stop arriving.
  // Both bases are by demand per Mac (Andrew, Oct 27): request load ignores request size. Your Mac
  // once its report has it; Macs like yours from the site's token-priced rows.
  const table = useMemo(
    () =>
      buildTable({
        ids,
        rows,
        basis,
        view: net,
        now,
        expected,
        ...(basis === 'own'
          ? {
              axis: ownAxis(own.report),
              levels: ownLevels(own.report, now),
            }
          : // Macs like yours has no demand-now or usual-demand reading of its own yet: blank,
            // never the request load read as demand.
            { axis: WORTH_AXIS, levels: NO_LEVELS }),
      }),
    [ids, rows, basis, net, now, expected, own.report],
  );
  const { axis } = table;
  const worth = axis.kind === 'worth';
  const level = worth ? 'demand' : 'load';
  // One model with numbers: say so, since nothing can be compared.
  const [soloId] = rows.size === 1 ? [...rows.keys()] : [];
  const soloName = soloId ? (names[soloId] ?? label(soloId)) : null;
  const chip = chipName(view?.classZones);
  // Cut at the spam fix it says so; all history names no day count (its report starts at 0).
  const days = ownSpan(own.report, range.preset === 'all');

  function choose(next: Basis) {
    setPickedBasis(next);
    remember(BASIS_KEY, next);
  }
  function toggle(id: string) {
    const next = ids.includes(id)
      ? ids.filter((x) => x !== id)
      : [...ids, id].slice(0, MAX_COLUMNS);
    if (!next.length) return;
    setPicked(next);
    setAsked(null);
    remember(MODELS_KEY, JSON.stringify(next));
  }
  function select(key: string) {
    setOpen((now) => (now === key ? null : key));
  }

  const found = (() => {
    if (!open) return null;
    const all = [
      ...table.now,
      ...table.rows.flatMap((r) => r.cells),
      ...table.usual,
    ];
    return all.find((c) => c.key === open) ?? null;
  })();
  const detail = found
    ? detailText({
        basis,
        name: label(found.model),
        cell: found,
        chip,
        days,
        live: worth ? !!own.report : net?.status === 'ok',
        axis,
      })
    : '';

  const loading = basis === 'pool' ? !view : !own.report;
  const failed = basis === 'pool' ? zones.error : own.error;
  // The chart comes before the answer and the table; it draws only when there are numbers.
  let chart: ReactNode = null;
  let body: ReactNode;
  if (loading)
    body = (
      <output className="analysis-compare-note">{failed || 'Loading…'}</output>
    );
  else if (basis === 'pool' && !priced)
    body = (
      <output className="analysis-compare-note">
        Macs like yours is being repriced by each model’s own tokens. Until then, Your Mac
        shows what this Mac earned.
      </output>
    );
  else if (basis === 'pool' && pool.size === 0)
    body = (
      <output className="analysis-compare-note">
        No public numbers for your Mac’s class yet.
      </output>
    );
  else if (basis === 'own' && mine.size === 0)
    body = (
      <output className="analysis-compare-note">
        Nothing measured on this Mac yet. It fills in as this Mac earns.
      </output>
    );
  else if (!ids.length)
    body = (
      <output className="analysis-compare-note">
        No models to compare yet.
      </output>
    );
  else {
    chart = <CompareChart table={table} names={names} basis={basis} />;
    body = (
      <>
        <table
          className="analysis-compare-table"
          style={{ '--cols': ids.length } as CSSProperties}
        >
          <caption className="sr-only">
            Cents per hour serving, by {worth ? 'demand' : 'load'} and model
          </caption>
          <colgroup>
            <col className="load" />
            {ids.map((id) => (
              <col key={id} />
            ))}
          </colgroup>
          <thead>
            <tr>
              <th scope="col" className="corner">
                {worth ? 'Demand per Mac (¢/h)' : 'Load'}
              </th>
              {ids.map((id) => (
                <th
                  scope="col"
                  key={id}
                  title={label(id)}
                  aria-current={asked === id ? 'true' : undefined}
                >
                  {serving.includes(id) && (
                    <span className="analysis-compare-serving">serving</span>
                  )}
                  <Swatch id={id} />
                  {headText(names[id])}
                  {basis === 'pool' && table.borrowed.has(id) ? '*' : ''}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[
              { key: 'now', title: 'Right now', cells: table.now },
              ...shownRows(table.rows).map((r) => ({
                key: String(r.bin),
                title: bandName(r.bin, axis),
                cells: r.cells,
              })),
              {
                key: 'usual',
                title: worth ? 'Usual demand' : 'Usual load',
                cells: table.usual,
              },
            ].map((row) => (
              <Fragment key={row.key}>
                <tr
                  className={
                    row.key === 'now'
                      ? 'now'
                      : row.key === 'usual'
                        ? 'sep usual'
                        : row.key === '1'
                          ? 'sep'
                          : undefined
                  }
                >
                  <th scope="row">{row.title}</th>
                  {row.cells.map((tc) => (
                    <Cell
                      key={tc.key}
                      tc={tc}
                      name={names[tc.model] ?? tc.model}
                      basis={basis}
                      axis={axis}
                      open={open === tc.key}
                      onSelect={select}
                    />
                  ))}
                </tr>
                {found && row.cells.some((c) => c.key === open) && (
                  <tr className="detail">
                    <td colSpan={ids.length + 1}>
                      <p>
                        {detail}
                        {found.row === 'now' && found.expected && (
                          <>
                            {' '}
                            <SourceTag
                              source={found.expected}
                              title={label(found.model)}
                            />
                          </>
                        )}
                      </p>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        <p className="sr-only" aria-live="polite">
          {detail}
        </p>
        <ul className="analysis-compare-legend">
          {table.anyBest && (
            <li>
              <i className="legend-best" aria-hidden="true" />
              Best at that {worth ? 'demand' : 'load'}
            </li>
          )}
          {table.anyRough && (
            <li>
              <span>
                <em>Gray</em>: under 5 h of data, a rough guess
              </span>
            </li>
          )}
          {table.anyFilled && (
            <li>
              <span>
                <em>≈</em>: too few hours at this {worth ? 'demand' : 'load'};
                your Mac’s pay per unit of {worth ? 'demand' : 'load'} times
                this row’s
              </span>
            </li>
          )}
          {table.anyEstimate && (
            <li>
              <span>
                <em>~</em>: expected pay for the next hour, from your Mac’s
                recent pay or Macs like yours
              </span>
            </li>
          )}
          <li>– Under 2 h of data</li>
          {basis === 'pool' && table.borrowed.size > 0 && (
            <li>
              * {chip ? `All ${chip} Macs` : 'Same chip'}, any memory size
            </li>
          )}
        </ul>
        {!only && !table.anyBest && (
          <p className="analysis-compare-note">
            {soloName
              ? basis === 'own'
                ? `Only ${soloName} has run on this Mac.`
                : `Only ${soloName} has numbers for Macs like yours.`
              : 'No best yet. Green needs two firm numbers at the same load.'}
          </p>
        )}
        {/* Two short sentences at most (spec §4 Models): where the numbers come from, and
            the one gesture. */}
        <p className="analysis-compare-note">
          {sourceText(basis, days)}
          {open ? '' : ' Select a number for details.'}
        </p>
      </>
    );
  }

  return (
    <section
      className="analysis-compare"
      aria-label={`Best model at each ${level}`}
      hidden={!enabled}
    >
      <h3 className="analysis-compare-title">
        {only ? `Pay at each ${level}` : `Best model at each ${level}`}
      </h3>
      <p className="analysis-compare-explain">{explainText(basis, axis)}</p>
      <fieldset className="analysis-compare-source">
        <legend className="sr-only">Numbers from</legend>
        <div className="app-result-toggle analysis-compare-basis">
          <button
            type="button"
            aria-pressed={basis === 'pool'}
            onClick={() => choose('pool')}
          >
            Macs like yours
          </button>
          <button
            type="button"
            aria-pressed={basis === 'own'}
            onClick={() => choose('own')}
          >
            Your Mac
          </button>
        </div>
      </fieldset>
      {/* Nothing to choose from when the chosen source has no numbers. */}
      {!only && candidates.length > MAX_COLUMNS && rows.size > 0 && (
        <details className="analysis-compare-pick">
          <summary>
            Models shown ({ids.length} of {candidates.length})
          </summary>
          <div>
            {[...candidates]
              .sort((a, b) => label(a).localeCompare(label(b)))
              .map((id) => {
                const on = ids.includes(id);
                return (
                  <button
                    type="button"
                    key={id}
                    aria-pressed={on}
                    disabled={!on && ids.length >= MAX_COLUMNS}
                    onClick={() => toggle(id)}
                  >
                    <Swatch id={id} />
                    {label(id)}
                  </button>
                );
              })}
          </div>
        </details>
      )}
      {chart}
      {/* No "Right now, X pays most" line: Models' "X pays best now" is the one answer
          (polish 1.62). The table's Right now row stays. */}
      {body}
    </section>
  );
}
