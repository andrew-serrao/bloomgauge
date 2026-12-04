'use client';
import { useState } from 'react';
import { modelColor } from '@/lib/model-earnings';
import { barPosition } from '@/lib/pay-zones';
import { OtherFigureTag } from './source-tag';
import {
  crossing,
  level,
  loadedNote,
  payAt,
  perHour,
  signedPerHour,
  STEPS,
  stepAtLeast,
  stepIndex,
  type PayCurve,
  type Rule,
  type Warning,
} from '@/lib/switch-rules';

// The chart's frame (viewBox units): the plot starts at L, is W wide and H tall from TOP.
const L = 56,
  W = 740,
  TOP = 10,
  H = 350,
  VIEW_W = 820,
  VIEW_H = 404;
const TICKS = [0, 0.1, 0.25, 0.5, 1, 2, 4];
const X = (p: number) => L + barPosition(p) * W;

/** Round ticks (in dollars, written in ¢) for the y axis, up to the highest pay shown with some room (at most 6 steps). */
function yTicks(max: number) {
  const want = Math.max(max, 0.01) * 1.05;
  const step =
    [0.005, 0.01, 0.02, 0.025, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5].find(
      (s) => Math.ceil(want / s) <= 6,
    ) ?? Math.ceil(want / 6);
  const n = Math.ceil(want / step);
  return Array.from({ length: n + 1 }, (_, i) => Number((i * step).toFixed(4)));
}

/** Pay by load (view C): what each model would earn on this Mac at each level of demand, its
 * line stopping where its data stops, against home's usual pay; the selected model's switch and
 * return points, where it crosses home, and a demand reading for every model at once. */
export function SwitchRulesCurves({
  models,
  home,
  curves,
  homeUsd,
  homeBand,
  selected,
  onSelect,
  rule,
  onRule,
  warnings,
  name,
  full,
  locked,
}: {
  /** Models with a rule row, in the page's order. */
  models: string[];
  home: string;
  curves: Record<string, PayCurve | null>;
  homeUsd: number | null;
  /** Home's middle half of 10-minute pay over the week, when known. */
  homeBand: [number, number] | null;
  selected: string;
  onSelect: (model: string) => void;
  rule: Rule;
  onRule: (patch: Partial<Rule>) => void;
  warnings: Warning[];
  name: (id: string) => string;
  full: (id: string) => string;
  locked: boolean;
}) {
  // The demand to read every model at: the selected rule's switch point to start with.
  const [di, setDi] = useState(() => stepIndex(rule.switchAt));
  const d = STEPS[di];
  const all = [home, ...models];
  // Every line is discounted by its loaded share: say so (the Demand tab's figures aren't).
  const shareNote = loadedNote(all.map((id) => curves[id]?.share));
  let highest = homeUsd != null ? homeUsd * 2 : 0.05;
  for (const id of all)
    for (const [, v] of curves[id]?.points ?? [])
      highest = Math.max(highest, v);
  const ticks = yTicks(highest);
  const yMax = ticks[ticks.length - 1];
  const Y = (u: number) => TOP + H - (Math.min(u, yMax) / yMax) * H;
  const line = (id: string) => {
    const c = curves[id];
    if (!c) return '';
    const pts: string[] = [];
    for (let i = 0; i <= 200; i++) {
      const p = i / 50;
      if (p > c.top + 1e-9) break;
      pts.push(`${X(p).toFixed(1)},${Y(payAt(c, p)!).toFixed(1)}`);
    }
    return pts.join(' ');
  };
  const sel = curves[selected] ?? null;
  const cross = crossing(sel, homeUsd);
  const crossStep = cross != null ? STEPS[stepAtLeast(cross)] : null;
  const homeName = name(home);
  const crossText =
    !sel || homeUsd == null
      ? `No pay figures for ${name(selected)} yet, so there is no line to read.`
      : cross == null
        ? `${name(selected)} hasn’t reached ${homeName}’s usual pay at any Load seen so far (data up to ${level(sel.top)}). A rule for it would likely lose money; leave it off, or try it for a while so this Mac gets its own numbers.`
        : `${name(selected)} beats ${homeName}’s usual pay from about Load ${level(cross)} (data up to ${level(sel.top)}).`;
  return (
    <div className="rules-curves">
      <div className="rules-curves-chart">
        <div className="rules-chips" role="group" aria-label="Model to set">
          {models.map((id) => (
            <button
              key={id}
              type="button"
              aria-pressed={id === selected}
              onClick={() => onSelect(id)}
            >
              <i style={{ background: modelColor(id) }} aria-hidden="true" />
              {name(id)}
            </button>
          ))}
        </div>
        <svg
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          role="img"
          aria-label={`Pay per hour against Load for each model. ${crossText}`}
        >
          {homeBand && (
            <rect
              className="rules-curves-band"
              x={L}
              width={W}
              y={Y(homeBand[1])}
              height={Math.max(0, Y(homeBand[0]) - Y(homeBand[1]))}
            />
          )}
          {ticks.map((t, i) => (
            <g key={t}>
              <line
                className={i ? 'rules-curves-grid' : 'rules-curves-axis'}
                x1={L}
                x2={L + W}
                y1={Y(t)}
                y2={Y(t)}
              />
              <text className="rules-curves-y" x={L - 8} y={Y(t) + 4}>
                {t === 0 ? '0¢' : perHour(t).replace('/h', '')}
              </text>
            </g>
          ))}
          {TICKS.map((t) => (
            <text key={t} className="rules-curves-x" x={X(t)} y={TOP + H + 18}>
              {t}
            </text>
          ))}
          <text className="rules-curves-x" x={L + W / 2} y={VIEW_H - 4}>
            Load (requests per Mac serving it)
          </text>
          {homeUsd != null && (
            <>
              <line
                className="rules-curves-home"
                x1={L}
                x2={L + W}
                y1={Y(homeUsd)}
                y2={Y(homeUsd)}
              />
              <text
                className="rules-curves-home-label"
                x={L + 6}
                y={Y(homeUsd) - 7}
              >
                {homeName}’s usual {perHour(homeUsd)}
              </text>
            </>
          )}
          {all.map((id) => (
            <polyline
              key={id}
              points={line(id)}
              fill="none"
              strokeLinejoin="round"
              strokeLinecap="round"
              style={{
                stroke: modelColor(id),
                strokeWidth: id === selected ? 4 : 2.5,
                opacity: id === selected || id === home ? 1 : 0.25,
              }}
            />
          ))}
          <line
            className="rules-curves-switch"
            x1={X(rule.switchAt)}
            x2={X(rule.switchAt)}
            y1={TOP}
            y2={TOP + H}
          />
          <line
            className="rules-curves-back"
            x1={X(rule.backBelow)}
            x2={X(rule.backBelow)}
            y1={TOP}
            y2={TOP + H}
          />
          <line
            className="rules-curves-read"
            x1={X(d)}
            x2={X(d)}
            y1={TOP}
            y2={TOP + H}
          />
          {cross != null && sel && (
            <circle
              className="rules-curves-cross"
              cx={X(cross)}
              cy={Y(payAt(sel, cross)!)}
              r={7}
            />
          )}
        </svg>
        <label className="rules-curves-demand">
          <span>
            Read at Load <strong>{level(d)}</strong>
          </span>
          <input
            type="range"
            min={0}
            max={STEPS.length - 1}
            step={1}
            value={di}
            aria-label="Load to read"
            onChange={(e) => setDi(Number(e.target.value))}
          />
        </label>
      </div>
      <aside className="rules-curves-side">
        <div className="rules-curves-card">
          <strong>{full(selected)}</strong>
          <p>{crossText}</p>
          <label className="rule-slider">
            <span>
              Switch at{' '}
              <strong className="rule-thr">{level(rule.switchAt)}</strong> ·
              back below{' '}
              <strong className="rule-back">{level(rule.backBelow)}</strong>
            </span>
            <input
              type="range"
              min={0}
              max={STEPS.length - 1}
              step={1}
              value={stepIndex(rule.switchAt)}
              disabled={locked}
              aria-label={`Switch point for ${name(selected)}`}
              onChange={(e) =>
                onRule({
                  switchAt: STEPS[Number(e.target.value)],
                  allowed: true,
                })
              }
            />
          </label>
          {crossStep != null && (
            <button
              type="button"
              className="rules-primary"
              disabled={locked}
              onClick={() =>
                onRule({
                  allowed: true,
                  switchAt: crossStep,
                  backBelow: STEPS[stepAtLeast(cross! * 0.7)],
                })
              }
            >
              Switch from where it beats {homeName} ({level(crossStep)})
            </button>
          )}
          {!rule.allowed && (
            <p className="rule-warning">
              Switching to {name(selected)} is off. Moving the slider turns it
              on.
            </p>
          )}
          {rule.allowed &&
            warnings.map((w) => (
              <p key={w.code} className="rule-warning">
                {w.text}
              </p>
            ))}
        </div>
        <table className="rules-curves-read-table">
          <caption>
            At Load {level(d)} <OtherFigureTag kind="curve" />
          </caption>
          <tbody>
            {all.map((id) => {
              const c = curves[id] ?? null;
              const e = payAt(c, d);
              const delta = e != null && homeUsd != null ? e - homeUsd : null;
              return (
                <tr
                  key={id}
                  data-dim={id !== selected && id !== home ? '' : undefined}
                >
                  <th scope="row">
                    <i
                      style={{ background: modelColor(id) }}
                      aria-hidden="true"
                    />
                    {name(id)}
                  </th>
                  <td>{e != null ? perHour(e) : 'no data'}</td>
                  <td
                    data-tone={
                      delta == null ? undefined : delta >= 0 ? 'up' : 'down'
                    }
                  >
                    {id === home
                      ? 'runs now'
                      : delta != null
                        ? signedPerHour(delta)
                        : ''}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="footnote">
          The white circle marks where the line crosses {homeName}’s usual pay.
          Lines stop where data stops: beyond a model’s data there is no figure,
          not a guess.
          {homeBand
            ? ` The shaded band is ${homeName}’s middle half of pay last week.`
            : ''}
          {shareNote ? ` ${shareNote}.` : ''}
        </p>
      </aside>
    </div>
  );
}
