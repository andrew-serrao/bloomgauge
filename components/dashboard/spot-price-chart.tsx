'use client';
// One model's listed price over the last 7 days, input and output $ per million tokens from
// the ten-minute public cells (/api/spot-price); a row of Analysis › Network's What each model
// pays opens it (1.63). Jason
// Gavris: "see how the token rates evolve over time"; Andrew, Oct 6. One axis, two lines,
// a legend and a hover readout; a missing price is a gap, never $0.
import { useEffect, useId, useMemo, useState, type MouseEvent } from 'react';
import { InfoTip } from './info-tip';
import { shortModel } from './shared';
import {
  priceInfo,
  priceText,
  readSpotPrice,
  SPOT_PRICE_HOURS,
  SPOT_PRICE_POLL_MS,
  axisDigits,
  type SpotPrice,
  type SpotPricePoint,
} from '@/lib/spot-price';

const W = 640;
const H = 200;
const PAD = { top: 14, right: 16, bottom: 26, left: 52 };
const SERIES = [
  { key: 'input', label: 'Input', color: 'var(--c-91bcff)' },
  { key: 'output', label: 'Output', color: 'var(--c-82efb5)' },
] as const;

function linePath(
  points: SpotPricePoint[],
  key: 'input' | 'output',
  x: (at: number) => number,
  y: (v: number) => number,
): string {
  let d = '';
  let previous: SpotPricePoint | null = null;
  for (const p of points) {
    const v = p[key];
    if (v == null) {
      previous = null;
      continue;
    }
    // A bucket missing between two readings breaks the line (ten-minute cells).
    const move = !previous || p.at - previous.at > 15 * 60;
    d += `${move ? 'M' : 'L'}${x(p.at).toFixed(1)} ${y(v).toFixed(1)}`;
    previous = p;
  }
  return d;
}

const dayLabel = (at: number) =>
  new Date(at * 1000).toLocaleDateString([], { weekday: 'short' });

export function SpotPriceChart({
  model,
  active,
  paused,
}: {
  /** The model whose week to show; null while none is picked. */
  model: string | null;
  active: boolean;
  paused: boolean;
}) {
  const [price, setPrice] = useState<SpotPrice | null>(null);
  const [failed, setFailed] = useState(false);
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  useEffect(() => {
    if (!model || !active || paused) return;
    const controller = new AbortController();
    const ask = async () => {
      try {
        const response = await fetch(
          `/api/spot-price?model=${encodeURIComponent(model)}&hours=${SPOT_PRICE_HOURS}`,
          { signal: controller.signal },
        );
        if (!response.ok) {
          setFailed(true);
          return;
        }
        setPrice(readSpotPrice(await response.json()));
        setFailed(false);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    };
    ask();
    const timer = setInterval(ask, SPOT_PRICE_POLL_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [model, active, paused]);
  const shown = price && model && price.model === model ? price : null;
  const chart = useMemo(() => {
    if (!shown) return null;
    const points = shown.history;
    const values = points.flatMap((p) =>
      [p.input, p.output].filter((v): v is number => v != null),
    );
    const max = values.length ? Math.max(...values) : 0;
    const top = max > 0 ? max * 1.15 : 1;
    const x = (at: number) =>
      PAD.left +
      ((at - shown.since) / Math.max(1, shown.until - shown.since)) *
        (W - PAD.left - PAD.right);
    const y = (v: number) =>
      H - PAD.bottom - (v / top) * (H - PAD.top - PAD.bottom);
    const digits = axisDigits(top);
    const ticks = [0, top / 2, top].map((v) => ({ v, y: y(v) }));
    // One label per local midnight in the week.
    const hours: { at: number; x: number }[] = [];
    for (let at = shown.since; at <= shown.until; at += 3600) {
      const d = new Date(at * 1000);
      if (d.getHours() === 0) hours.push({ at, x: x(at) });
    }
    return {
      points,
      any: values.length > 0,
      x,
      y,
      ticks,
      digits,
      hours,
      paths: SERIES.map((s) => ({ ...s, d: linePath(points, s.key, x, y) })),
    };
  }, [shown]);
  const nearest =
    chart && hover != null && chart.points.length
      ? chart.points.reduce((best, p) =>
          Math.abs(chart.x(p.at) - hover) < Math.abs(chart.x(best.at) - hover)
            ? p
            : best,
        )
      : null;
  const onMove = (event: MouseEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setHover(((event.clientX - rect.left) / rect.width) * W);
  };
  const name = model ? shortModel(model) : null;
  const now = shown?.current ?? null;
  return (
    <section className="panel spot-price-panel" aria-labelledby={`${id}-title`}>
      <div className="panel-heading">
        <div>
          <h2 id={`${id}-title`}>{name ?? 'This model'}, last 7 days</h2>
          <InfoTip label="About the price">
            <p>{priceInfo(name, now)}</p>
            <p>
              Listed prices every 10 minutes over the last 7 days, in dollars
              per million tokens. Darkbloom’s public price list sets them; this
              Mac’s own earnings are confirmed separately.
            </p>
          </InfoTip>
        </div>
        <p className="spot-price-now" data-status={now?.status ?? 'unknown'}>
          {now?.inputUSDPerMillion != null
            ? `Price ${priceText(now.inputUSDPerMillion)} in / ${priceText(now.outputUSDPerMillion)} out per M tokens`
            : 'Price —'}
        </p>
      </div>
      {!model ? (
        <p className="small muted">No model is serving: no price to show.</p>
      ) : failed && !shown ? (
        <p className="small muted">The price list can’t be read right now.</p>
      ) : chart && chart.any ? (
        <>
          <svg
            className="spot-price-chart"
            viewBox={`0 0 ${W} ${H}`}
            role="img"
            aria-label={`Listed price for ${name} over the last 7 days, input and output, dollars per million tokens`}
            onMouseMove={onMove}
            onMouseLeave={() => setHover(null)}
          >
            {chart.ticks.map((t) => (
              <g key={t.v} className="spot-price-grid">
                <line x1={PAD.left} x2={W - PAD.right} y1={t.y} y2={t.y} />
                <text x={PAD.left - 6} y={t.y + 4} textAnchor="end">
                  {priceText(t.v, chart.digits)}
                </text>
              </g>
            ))}
            {chart.hours.map((h) => (
              <text
                key={h.at}
                className="spot-price-axis"
                x={h.x}
                y={H - 8}
                textAnchor="middle"
              >
                {dayLabel(h.at)}
              </text>
            ))}
            {chart.paths.map((s) => (
              <path
                key={s.key}
                d={s.d}
                className="spot-price-line"
                style={{ stroke: s.color }}
              />
            ))}
            {nearest && (
              <g className="spot-price-cursor">
                <line
                  x1={chart.x(nearest.at)}
                  x2={chart.x(nearest.at)}
                  y1={PAD.top}
                  y2={H - PAD.bottom}
                />
                {SERIES.map((s) =>
                  nearest[s.key] != null ? (
                    <circle
                      key={s.key}
                      cx={chart.x(nearest.at)}
                      cy={chart.y(nearest[s.key] as number)}
                      r={4}
                      style={{ fill: s.color }}
                    />
                  ) : null,
                )}
              </g>
            )}
          </svg>
          <div className="spot-price-legend">
            {SERIES.map((s) => (
              <span key={s.key}>
                <i style={{ background: s.color }} aria-hidden="true" />
                {s.label}
              </span>
            ))}
            <output aria-live="polite">
              {nearest
                ? `${new Date(nearest.at * 1000).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' })} · ${priceText(nearest.input)} in / ${priceText(nearest.output)} out`
                : 'Hover for a reading'}
            </output>
          </div>
          <details className="spot-price-table">
            <summary>As a table</summary>
            <table>
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Input $/M</th>
                  <th>Output $/M</th>
                </tr>
              </thead>
              <tbody>
                {chart.points.map((p) => (
                  <tr key={p.at}>
                    <td>
                      {new Date(p.at * 1000).toLocaleString([], {
                        weekday: 'short',
                        hour: 'numeric',
                        minute: '2-digit',
                      })}
                    </td>
                    <td>{priceText(p.input)}</td>
                    <td>{priceText(p.output)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      ) : (
        <p className="small muted">
          {shown
            ? `No listed price for ${name} in the last 7 days yet.`
            : 'Reading the price list…'}
        </p>
      )}
    </section>
  );
}
