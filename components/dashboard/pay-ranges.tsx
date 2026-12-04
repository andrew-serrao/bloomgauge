'use client';
// What each model pays now as ranked ranges (Andrew, Oct 27: the strip put the lower models' bars
// "out to the right"; C1 picked, the curve retired). One row a model, best first, each a bar from
// the low to the high of its band and a dot at its expected pay (the figure the Manager uses), all
// on one cents-an-hour axis (lib/pay-ranges.ts). A row's place on the page is its rank; its bar's
// place on the axis is its pay. Dashed and dotless where there are too few hours to say (`rough`).
// With `onPick` a row is a button (the 1.66 history chart, C2).
import type { CSSProperties } from 'react';
import { groupBandOf } from '@/lib/expected-pay';
import type { Band } from '@/lib/expected-pay';
import { defaultShown } from '@/lib/model-scores';
import { modelColor } from '@/lib/model-earnings';
import { bandCentsText } from '@/lib/model-pay';
import { rangePlan, rangeTickText } from '@/lib/pay-ranges';
import { typicalGroupText } from '@/lib/typical-mac';
import { Swatch } from './analysis-compare';
import type { PayNow } from './model-scores';
import {
  NOT_IN_LIST,
  NOT_IN_LIST_TITLE,
  notInManagerList,
  type ManagerList,
} from '@/lib/paid-builds';
import type { StepInput } from '@/lib/estimate-source';
import { SourceBarsMark, SourceTag } from './source-tag';
import './model-scores.css';
import './pay-ranges.css';

export type PayRangeRow = {
  id: string;
  name: string;
  /** In cents an hour; null: nothing to draw, the row says "–". */
  band: Band | null;
  serving?: boolean;
  /** The band is the typical Mac of this type's, not this Mac's: its tag ("M5 Pro 48 GB Macs")
   * and what the hover says. */
  group?: { tag: string; title: string } | null;
  /** The ladder step behind the band (lib/estimate-source.ts). */
  source?: StepInput | null;
  /** A tag after the name with its hover ("not in your Manager list", lib/paid-builds.ts). */
  note?: { tag: string; title: string } | null;
};

const clock = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

const pct = (f: number) => `${(f * 100).toFixed(2)}%`;

export function PayRanges({
  rows,
  picked,
  onPick,
}: {
  /** Best first. */
  rows: readonly PayRangeRow[];
  /** The row whose history the chart shows (with `onPick`). */
  picked?: string | null;
  onPick?: (id: string) => void;
}) {
  const plan = rangePlan(rows);
  const at = new Map(plan.rows.map((r) => [r.id, r]));
  return (
    <div className="pay-ranges">
      <ul
        className="pay-ranges-list"
        aria-label="What each model pays now, best first"
      >
        {rows.map((row) => {
          const p = at.get(row.id);
          const style = { '--c': modelColor(row.id) } as CSSProperties;
          const body = (
            <>
              <span className="pay-range-name">
                <Swatch id={row.id} />
                <span>{row.name}</span>
                {row.serving && <span className="scores-serving">serving</span>}
                {row.note && (
                  <span className="pay-range-note" title={row.note.title}>
                    {row.note.tag}
                  </span>
                )}
                {row.group && (
                  <span className="pay-range-group" title={row.group.title}>
                    {row.group.tag}
                  </span>
                )}
              </span>
              <span className="pay-range-track" aria-hidden="true">
                {plan.ticks.map((t) => (
                  <i
                    key={t}
                    className="pay-range-grid"
                    style={{ left: pct(t / plan.max) }}
                  />
                ))}
                {p && (
                  <span
                    className={
                      p.rough
                        ? 'pay-range-bar rough'
                        : row.group
                          ? 'pay-range-bar group'
                          : 'pay-range-bar'
                    }
                    style={
                      {
                        left: pct(p.low),
                        '--w': pct(Math.max(p.high - p.low, 0)),
                      } as CSSProperties
                    }
                  />
                )}
                {p?.middle && (
                  <span
                    className="pay-range-middle"
                    style={
                      {
                        left: pct(p.middle.low),
                        '--w': pct(Math.max(p.middle.high - p.middle.low, 0)),
                      } as CSSProperties
                    }
                  />
                )}
                {p && !p.rough && (
                  <span
                    className={
                      row.group ? 'pay-range-dot ring' : 'pay-range-dot'
                    }
                    style={{ left: pct(p.mid) }}
                  />
                )}
              </span>
              <span
                className={
                  p?.rough
                    ? 'pay-range-text rough'
                    : row.group
                      ? 'pay-range-text group'
                      : 'pay-range-text'
                }
                title={row.group?.title}
              >
                {row.band ? bandCentsText(row.band.low, row.band.high) : '–'}
                {row.band && <small>/h</small>}
                {/* A picker row is a button: the bars alone there (no button in a button). */}
                {row.band &&
                  row.source &&
                  (onPick ? (
                    <SourceBarsMark source={row.source} />
                  ) : (
                    <SourceTag
                      source={row.source}
                      title={`${row.name} · ${bandCentsText(row.band.low, row.band.high)}/h`}
                      className="align-end"
                    />
                  ))}
              </span>
            </>
          );
          return (
            <li key={row.id} style={style}>
              {onPick ? (
                <button
                  type="button"
                  className="pay-range"
                  aria-pressed={picked === row.id}
                  onClick={() => onPick(row.id)}
                >
                  {body}
                </button>
              ) : (
                <div className="pay-range">{body}</div>
              )}
            </li>
          );
        })}
      </ul>
      <div className="pay-ranges-axis" aria-hidden="true">
        <span className="pay-ranges-ticks">
          {plan.ticks.map((t) => (
            <span key={t} style={{ left: pct(t / plan.max) }}>
              {rangeTickText(t)}
            </span>
          ))}
        </span>
      </div>
    </div>
  );
}

/** What each model pays now as ranked ranges, from usePayNow's readings: the best five and the
 * model this Mac serves (defaultShown), each its expected pay's band; a model without one shows
 * "–". Where the curve's lines stood on Overview and What pays now (Andrew, Oct 27). */
export function PaysNowRanges({
  pay,
  list = null,
}: {
  pay: PayNow;
  /** The Manager list, for the "not in your Manager list" tag (lib/paid-builds.ts). */
  list?: ManagerList | null;
}) {
  const shown = new Set(defaultShown(pay.rank));
  const rows = pay.rank
    .filter((r) => shown.has(r.id))
    .map((r) => {
      const e = pay.expected?.get(r.id);
      const band = e ? groupBandOf(e) : null;
      const g = band?.group;
      return {
        id: r.id,
        name: pay.label(r.id),
        band,
        serving: r.serving,
        group: g
          ? {
              tag: g.live
                ? `${typicalGroupText(g.group)} · last hour`
                : typicalGroupText(g.group),
              title: groupTitle(e!.scored, g),
            }
          : null,
        // Every row keeps its source tag, the typical Mac's range or not (Andrew Oct 29).
        source: e ?? null,
        note: notInManagerList(list, r.id)
          ? { tag: NOT_IN_LIST, title: NOT_IN_LIST_TITLE }
          : null,
      };
    });
  const firstGroup = rows.map((r) => r.band?.group).find(Boolean) ?? null;
  const groupTag = firstGroup ? typicalGroupText(firstGroup.group) : null;
  const groupLive = !!firstGroup?.live;
  const measured = pay.rank.some(
    (r) => typeof pay.expected?.get(r.id)?.scored === 'number',
  );
  // Own bars hold a pay rate over 3 hours (Andrew, Oct 29): one hour is mostly luck.
  const span = Math.max(
    1,
    ...pay.rank.map((r) => pay.expected?.get(r.id)?.bandHours ?? 1),
  );
  return (
    <>
      <PayRanges rows={rows} />
      <p className="demand-sub">
        {/* An estimator that sends `scored` sends its 10%–90% band (#142); an older one ×/÷3,
            which held about 3 hours in 4. */}
        {span > 1
          ? `Bar: your pay per hour in 8 of 10 past ${span}-hour stretches. Dot: the expected pay the Manager uses.`
          : `Bar: where ${measured ? '8 in 10' : 'about 3 in 4'} past hours landed. Dot: the expected pay the Manager uses.`}
        {groupTag
          ? groupLive
            ? ` Ring: the Manager's figure on what ${groupTag} were paid over the last 60 minutes, where this Mac has under 10 hours.`
            : ` Ring: the Manager's figure on the typical ${groupTag.replace(/ Macs$/, ' Mac')}'s range over the last day, where this Mac has under 10 hours.`
          : ''}
        {rows.some((r) => r.band?.middle && !r.band.rough)
          ? ' Darker: where half of them landed.'
          : ''}
        {rows.some((r) => r.band?.rough) ? ' Dashed: too few hours.' : ''}
      </p>
    </>
  );
}

/** The hover on a row drawn from other Macs: why, and what it stands on. */
function groupTitle(
  scored: number | null,
  g: NonNullable<ReturnType<typeof groupBandOf>['group']>,
) {
  const own =
    scored && scored > 0
      ? `This Mac has ${scored} hour${scored === 1 ? '' : 's'} on it, too few to size a range.`
      : 'This Mac has too few hours on it to size a range.';
  if (g.live)
    return `${own} This is what ${typicalGroupText(g.group)} were really paid over their last 60 minutes (${g.macs} Mac${g.macs === 1 ? '' : 's'}, to ${clock(g.live)}), with how far one Mac's hour strays. The order is still this Mac's expected pay.`;
  const day = g.window <= 24 ? 'the last day' : 'the last two days';
  return `${own} This is the typical ${typicalGroupText(g.group).replace(/ Macs$/, ' Mac')}: ${g.hours} hours in ${day}, ${g.macs} or more Macs each hour, priced at list. The order is still this Mac's expected pay.`;
}
