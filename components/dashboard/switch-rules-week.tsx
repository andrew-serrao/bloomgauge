'use client';
import { useMemo } from 'react';
import { modelColor } from '@/lib/model-earnings';
import {
  signed,
  usd,
  type OwnScale,
  type ReplayResult,
  type Summary,
} from '@/lib/switch-rules';

export type Plan = 'setup' | 'manager' | 'stay';

const dayLabel = (at: number) =>
  new Date(at * 1000).toLocaleDateString('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  });

/** Last week (view D): the setup, the Manager alone (its demand-spike lane, approximated; left
 * out while that lane is off) and staying home, replayed on this Mac's last 7 days of network
 * demand; each square one hour (6 on a phone), coloured by the model this Mac would have run. */
export function SwitchRulesWeek({
  sum,
  plan,
  onPlan,
  home,
  from,
  step,
  day,
  name,
  managerLabel = 'Manager alone (approximation)',
  blockHours = 1,
  scales = {},
  priced = [],
}: {
  sum: Summary;
  plan: Plan;
  onPlan: (plan: Plan) => void;
  home: string;
  from: number;
  step: number;
  day: Int32Array;
  name: (id: string) => string;
  /** "Manager alone (approximation)"; null while its demand-spike lane is off in this build
   * (then it equals staying home, so the plan isn't shown). */
  managerLabel?: string | null;
  /** Hours per square: 1, or 6 on a phone. */
  blockHours?: number;
  /** ownScales: each model's curve matched to this Mac's own hours. */
  scales?: Record<string, OwnScale>;
  /** The models the replay prices (those with a curve). */
  priced?: string[];
}) {
  const homeName = name(home);
  const plans: { id: Plan; label: string; result: ReplayResult }[] = [
    {
      id: 'setup',
      label: 'Your rules',
      result: sum.setup,
    },
    ...(managerLabel
      ? [{ id: 'manager' as const, label: managerLabel, result: sum.manager }]
      : []),
    { id: 'stay', label: `Stay on ${homeName}`, result: sum.stay },
  ];
  const shown = plans.find((p) => p.id === plan) ?? plans[0];
  const res = shown.result;
  // Each day's squares: the windows in each block of hours (local time), counted by model.
  const grid = useMemo(() => {
    const days: {
      index: number;
      at: number;
      cells: { counts: Map<string, number>; switched: boolean }[];
    }[] = [];
    const blocks = Math.ceil(24 / blockHours);
    for (let i = 0; i < day.length; i++) {
      const at = from + i * step;
      if (!days.length || days[days.length - 1].index !== day[i])
        days.push({
          index: day[i],
          at,
          cells: Array.from({ length: blocks }, () => ({
            counts: new Map(),
            switched: false,
          })),
        });
      const cell =
        days[days.length - 1].cells[
          Math.floor(new Date(at * 1000).getHours() / blockHours)
        ];
      const l = res.label[i];
      if (l != null) cell.counts.set(l, (cell.counts.get(l) ?? 0) + 1);
      if (res.switched[i]) cell.switched = true;
    }
    return days;
  }, [res, from, step, day, blockHours]);
  const used = new Set(res.label);
  const blocks = Math.ceil(24 / blockHours);
  return (
    <div className="rules-week">
      <div className="rules-week-plans" role="group" aria-label="Plan to show">
        {plans.map((p) => {
          const delta = p.result.total - sum.stay.total;
          return (
            <button
              key={p.id}
              type="button"
              aria-pressed={shown.id === p.id}
              onClick={() => onPlan(p.id)}
            >
              <span>{p.label}</span>
              <strong>{usd(p.result.total)}</strong>
              <small
                data-tone={
                  p.id === 'stay' ? undefined : delta >= 0 ? 'up' : 'down'
                }
              >
                {p.id === 'stay'
                  ? 'the baseline'
                  : `${signed(delta)} vs staying on ${homeName}`}
              </small>
              <small>
                {p.result.trips} switch{p.result.trips === 1 ? '' : 'es'} ·{' '}
                {((p.result.awayWindows * step) / 3600).toFixed(1)} h away
              </small>
            </button>
          );
        })}
      </div>
      <WeekBasis scales={scales} priced={priced} name={name} />
      <div className="rules-week-grid-wrap">
        <div
          className="rules-week-grid"
          style={{ ['--blocks' as string]: blocks }}
          role="table"
          aria-label={`${shown.label}, hour by hour`}
        >
          <div className="rules-week-row rules-week-hours" role="row">
            <span role="columnheader" />
            {Array.from({ length: blocks }, (_, b) => (
              <span key={b} role="columnheader">
                {blockHours > 1 || b % 3 === 0 ? b * blockHours : ''}
              </span>
            ))}
            <span role="columnheader">earned</span>
          </div>
          {grid.map((d) => (
            <div key={d.index} className="rules-week-row" role="row">
              <span role="rowheader">{dayLabel(d.at)}</span>
              {d.cells.map((cell, b) => {
                const top = [...cell.counts].sort(
                  (x, y) => y[1] - x[1],
                )[0]?.[0];
                const mixed = cell.counts.size > 1 || cell.switched;
                const when = `${dayLabel(d.at)} ${b * blockHours}:00`;
                return (
                  <span
                    key={b}
                    role="cell"
                    className="rules-week-cell"
                    data-empty={top ? undefined : ''}
                    data-mixed={(top && mixed) || undefined}
                    style={top ? { background: modelColor(top) } : undefined}
                    title={
                      top
                        ? `${when} · ${name(top)}${mixed ? ' (switched in this time)' : ''}`
                        : `${when} · no data`
                    }
                  />
                );
              })}
              <span role="cell" className="rules-week-total">
                {usd(res.byDay[d.index] ?? 0)}
              </span>
            </div>
          ))}
        </div>
      </div>
      <ul className="rules-week-legend" aria-label="Colours">
        {[home, ...[...used].filter((m) => m !== home)].map((m) => (
          <li key={m}>
            <i style={{ background: modelColor(m) }} aria-hidden="true" />
            {name(m)}
            {m === home ? ' (runs now)' : ''}
          </li>
        ))}
        <li>
          <i className="rules-week-mixed-key" aria-hidden="true" />
          switched in this time
        </li>
      </ul>
    </div>
  );
}

const scaleText = (k: number) => `x${k < 10 ? k.toFixed(2) : Math.round(k)}`;

/** Where the replay's $ come from (Andrew Oct 29: own + load + chip group): Macs like yours at
 * each hour's load, matched to this Mac's own pay on each model it ran; the rest as they are. */
function WeekBasis({
  scales,
  priced,
  name,
}: {
  scales: Record<string, OwnScale>;
  priced: string[];
  name: (id: string) => string;
}) {
  const own = priced.filter((m) => scales[m]);
  const rest = priced.filter((m) => !scales[m]);
  return (
    <p className="rules-week-basis">
      Each hour is priced from <b>Macs like yours at that hour’s load</b>
      {own.length ? (
        <>
          , then matched to what <b>this Mac</b> was really paid on that model
          last week:{' '}
          {own.map((m, i) => (
            <span key={m}>
              {i ? ' · ' : ''}
              {name(m)} <b>{scaleText(scales[m].scale)}</b> (
              {scales[m].hours} h of your own)
            </span>
          ))}
        </>
      ) : (
        '. This Mac has under 3 paid hours of its own on these models this week, so none are matched to it yet.'
      )}
      {own.length > 0 && rest.length > 0 && (
        <>
          <br />
          Under 3 hours of your own last week ({rest.map(name).join(', ')}):
          Macs like yours only, rough.
        </>
      )}
    </p>
  );
}
