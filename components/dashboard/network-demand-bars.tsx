'use client';
// The rows of Analysis › Network › Network demand (network-demand.tsx), Andrew Oct 22: all models
// together, then each model, every row a run of bars on its own scale so a small model or a burst
// can be read. Tap a bar to read that bar for every row; tap a name to enlarge its row and read the
// model's last 24 hours as Darkbloom published them (1.64).
import { ChevronDown } from 'lucide-react';
import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { InfoTip } from './info-tip';
import {
  ALL,
  answerSize,
  axisMarks,
  barAxis,
  CHANGE_MIN,
  changeText,
  changeTone,
  factsLine,
  labelChip,
  lineTotal,
  olderBreak,
  peakOf,
  rowChange,
  type AxisMark,
  type DemandBucket,
  type DemandFacts,
  type DemandLine,
  type DemandMeasure,
  type DemandUnit,
  type OlderFile,
  type WeekChange,
} from '@/lib/network-demand';

const num = (v: number, digits = 0) =>
  v.toLocaleString('en-US', { maximumFractionDigits: digits });
export const compact = (v: number) =>
  new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumFractionDigits: v >= 1e6 ? 2 : 1,
  })
    .format(v)
    .replace('K', 'k');
// Axis ticks sit at round heights above the tallest bar: two digits.
const axis = (v: number) => compact(v === 0 ? 0 : Number(v.toPrecision(2)));
const local = (at: number, options: Intl.DateTimeFormatOptions) =>
  new Date(at * 1000).toLocaleString([], options);
const hourOf = (at: number) => new Date(at * 1000).getHours();
export const dayText = (at: number) =>
  local(at, { month: 'short', day: 'numeric' });
const markText = (text: AxisMark['text'], at: number) =>
  text === 'hour'
    ? local(at, { hour: 'numeric' })
    : text === 'weekday'
      ? local(at, { weekday: 'short' })
      : text === 'weekday-date'
        ? `${local(at, { weekday: 'short' })} ${local(at, { day: 'numeric' })}`
        : dayText(at);

/** The time one bar spans: "Fri, Oct 16, 12 PM to 6 PM", "Oct 22, 3 PM", "Fri, Oct 16", "Week of Oct 12". */
export function barLabel(
  unit: DemandUnit,
  bar: { from: number; to: number },
): string {
  const date = { weekday: 'short', month: 'short', day: 'numeric' } as const;
  if (unit === 'hour')
    return local(bar.from, { month: 'short', day: 'numeric', hour: 'numeric' });
  if (unit === '6h')
    return `${local(bar.from, date)}, ${local(bar.from, { hour: 'numeric' })} to ${local(bar.to, { hour: 'numeric' })}`;
  if (unit === 'week') return `Week of ${dayText(bar.from)}`;
  return local(bar.from, date);
}

/** A row of bars is this tall; an enlarged row, with its value axis and times, this tall. */
const SMALL = 40;
const LARGE = 150;

function useWidth(ref: RefObject<HTMLElement | null>) {
  const [width, setWidth] = useState(300);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => {
      const w = Math.round(el.clientWidth);
      if (w > 0) setWidth(w);
    };
    read();
    const observer = new ResizeObserver(read);
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

function RowBars({
  line,
  buckets,
  unit,
  measure,
  picked,
  onPick,
  large,
  breakAt,
  facts,
  answer,
  slider,
}: {
  line: DemandLine;
  buckets: DemandBucket[];
  unit: DemandUnit;
  measure: DemandMeasure;
  picked: number | null;
  onPick: (index: number | null) => void;
  large: boolean;
  /** Where the older file's hours end, in bars from the left (olderBreak), or null. */
  breakAt: number | null;
  /** The model's last 24 hours, under its enlarged bars. */
  facts: string;
  /** Answer size on Macs like this one while the model is in a wave there (answerSize). */
  answer?: ReturnType<typeof answerSize>;
  /** The one row a keyboard reaches: a slider over it moves the pick bar by bar. */
  slider?: { text: string };
}) {
  const ref = useRef<HTMLDivElement>(null);
  const width = useWidth(ref);
  const n = line.values.length;
  const height = large ? LARGE : SMALL;
  const left = large ? 38 : 0,
    right = large ? 4 : 0,
    top = large ? 8 : 14,
    bottom = large ? 20 : 2;
  const peak = peakOf(line.values);
  const scale = large ? barAxis(peak) : null;
  const ceiling = scale ? scale.top : peak * 1.04;
  const inner = Math.max(1, width - left - right),
    plotHeight = height - top - bottom;
  const y = (v: number) => top + plotHeight - (v / ceiling) * plotHeight;
  const band = inner / Math.max(1, n);
  const bar = Math.min(band, Math.max(1.6, band * (n <= 8 ? 0.62 : 0.78)));
  const tallest = Math.max(0, ...line.values.map((v) => v ?? 0));
  const pick = (clientX: number) => {
    const box = ref.current?.getBoundingClientRect();
    if (!box || !n || !box.width) return;
    const x = ((clientX - box.left) / box.width) * width - left;
    const index = Math.min(n - 1, Math.max(0, Math.floor(x / band)));
    onPick(picked === index ? null : index);
  };
  return (
    <div role="cell" className="network-demand-plot" ref={ref}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        style={{ height }}
        role="img"
        aria-label={`${line.label} ${measure}, ${tallest ? `peak ${compact(tallest)}` : 'none'}`}
        onClick={(e) => pick(e.clientX)}
      >
        {scale ? (
          scale.ticks.map((tick) => (
            <g key={tick}>
              <line
                className={
                  tick === 0 ? 'network-demand-base' : 'network-demand-grid'
                }
                x1={left}
                x2={width - right}
                y1={y(tick)}
                y2={y(tick)}
              />
              <text
                className="network-demand-tick"
                x={left - 6}
                y={y(tick) + 3.5}
                textAnchor="end"
              >
                {tick ? axis(tick) : '0'}
              </text>
            </g>
          ))
        ) : (
          <>
            <line
              className="network-demand-base"
              x1={0}
              x2={width}
              y1={height - 1}
              y2={height - 1}
            />
            {tallest > 0 && (
              <>
                <line
                  className="network-demand-peak"
                  x1={0}
                  x2={width}
                  y1={y(peak)}
                  y2={y(peak)}
                />
                <text className="network-demand-tick" x={0} y={y(peak) - 3}>
                  peak {compact(tallest)}
                </text>
              </>
            )}
          </>
        )}
        {picked !== null && (
          <rect
            className="network-demand-pick"
            x={left + picked * band}
            y={0}
            width={band}
            height={height}
          />
        )}
        {line.values.map((v, i) => {
          const x = left + i * band + (band - bar) / 2;
          if (v === null)
            return (
              <line
                key={i}
                className="network-demand-gap"
                x1={x}
                x2={x + bar}
                y1={y(0) - 1}
                y2={y(0) - 1}
              />
            );
          const h = Math.max(v > 0 ? 1 : 0, y(0) - y(v));
          return (
            <rect
              key={i}
              x={x}
              y={y(0) - h}
              width={bar}
              height={h}
              fill={line.color}
              opacity={
                picked !== null && picked !== i
                  ? 0.3
                  : buckets[i]?.partial
                    ? 0.6
                    : 1
              }
            />
          );
        })}
        {breakAt !== null && (
          <line
            className="network-demand-older"
            x1={left + breakAt * band}
            x2={left + breakAt * band}
            y1={large ? top : 0}
            y2={height - bottom}
          />
        )}
        {large &&
          axisMarks(
            unit,
            buckets.map((b) => b.from),
            band,
            hourOf,
          ).map((m) => (
            <text
              key={`${m.index}-${m.align}`}
              className="network-demand-tick"
              x={left + m.at * band}
              y={height - 5}
              textAnchor={m.align}
            >
              {markText(m.text, buckets[m.index].from)}
            </text>
          ))}
      </svg>
      {large && facts && <p className="network-demand-facts">{facts}</p>}
      {large && answer && (
        <div className="network-demand-answer">
          <span>Macs like yours</span>
          <span
            className="network-demand-answer-track"
            role="img"
            aria-label={`${answer.now} tokens out a request now, usually ${answer.usual}`}
          >
            <i style={{ width: `${Math.max(2, answer.share * 100)}%` }} />
          </span>
          <span className="network-demand-answer-num">
            {answer.now} <small>/ {answer.usual} out</small>
          </span>
          <InfoTip label="About Macs like yours">
            Tokens out a request on Macs like yours, now against usual. Pay
            follows tokens.
          </InfoTip>
        </div>
      )}
      {slider && n > 0 && (
        <input
          type="range"
          className="network-demand-slider"
          min={0}
          max={n - 1}
          step={1}
          value={picked ?? n - 1}
          aria-label="Inspect network demand"
          aria-valuetext={slider.text}
          onChange={(e) => onPick(Number(e.target.value))}
          onKeyDown={(e) => {
            // Nothing picked: the first arrow starts at the nearest end, Escape clears.
            if (e.key === 'Escape' && picked !== null) {
              e.preventDefault();
              onPick(null);
            } else if (
              picked === null &&
              ['ArrowLeft', 'ArrowDown', 'End'].includes(e.key)
            ) {
              e.preventDefault();
              onPick(n - 1);
            } else if (
              picked === null &&
              ['ArrowRight', 'ArrowUp', 'Home'].includes(e.key)
            ) {
              e.preventDefault();
              onPick(0);
            }
          }}
        />
      )}
    </div>
  );
}

export function NetworkDemandBars({
  lines,
  buckets,
  unit,
  measure,
  picked,
  onPick,
  week,
  allWeek,
  rest,
  older,
  facts,
}: {
  /** All models first, then each model: the card's rows. */
  lines: DemandLine[];
  buckets: DemandBucket[];
  unit: DemandUnit;
  measure: DemandMeasure;
  picked: number | null;
  onPick: (index: number | null) => void;
  week: WeekChange | null;
  /** The first row's week: the whole network's when saved, else the models'. */
  allWeek: WeekChange | null;
  rest: string[];
  older: OlderFile | null;
  facts: DemandFacts | null;
}) {
  const [open, setOpen] = useState<string | null>(null);
  if (!lines.length) return null;
  const total = lineTotal(lines[0].values, picked);
  const bar = picked === null ? undefined : buckets[picked];
  const slider = {
    text: bar
      ? `${barLabel(unit, bar)}, ${total === null ? 'no reading' : `${num(total, 0)} ${measure}`}${bar.partial ? ', partial' : ''}`
      : `Whole period, ${compact(total ?? 0)} ${measure}`,
  };
  return (
    <div
      className="network-demand-bars"
      role="table"
      aria-label="Demand by model"
    >
      <div className="network-demand-head" role="row">
        <span className="network-demand-who" role="columnheader">
          Model
        </span>
        <span className="network-demand-over" role="columnheader">
          Over time
        </span>
        <span className="network-demand-num" role="columnheader">
          {measure === 'tokens' ? 'Tokens' : 'Requests'}
        </span>
        <span className="network-demand-share" role="columnheader">
          Share
        </span>
        <span
          className="network-demand-change"
          role="columnheader"
          title="The last 7 days against the 7 before"
        >
          Week
        </span>
      </div>
      {lines.map((line) => {
        const value = lineTotal(line.values, picked);
        const share = value === null || !total ? null : value / total;
        const change = rowChange(
          week,
          line.id,
          rest,
          CHANGE_MIN[measure],
          allWeek,
        );
        const large = open === line.id;
        const model = facts?.models[line.id];
        const chip = labelChip(model);
        return (
          <div
            className="network-demand-row"
            role="row"
            key={line.id}
            data-all={line.id === ALL ? '' : undefined}
          >
            <span className="network-demand-who" role="rowheader">
              <button
                type="button"
                className="network-demand-name"
                aria-expanded={large}
                onClick={() => setOpen(large ? null : line.id)}
              >
                <i style={{ background: line.color }} aria-hidden="true" />
                <span>
                  {line.label}
                  {chip && (
                    <span className="network-demand-chip" data-tone={chip.tone}>
                      {chip.text}
                    </span>
                  )}
                </span>
                <ChevronDown size={14} aria-hidden="true" />
              </button>
            </span>
            <span className="network-demand-num" role="cell">
              {value === null ? '—' : compact(value)}
            </span>
            <span className="network-demand-share" role="cell">
              {share === null
                ? '—'
                : `${num(share * 100, share < 0.1 ? 1 : 0)}%`}
            </span>
            <span
              className="network-demand-change"
              role="cell"
              data-tone={changeTone(change)}
            >
              {change === null ? '—' : changeText(change)}
            </span>
            <RowBars
              line={line}
              buckets={buckets}
              unit={unit}
              measure={measure}
              picked={picked}
              onPick={onPick}
              large={large}
              breakAt={olderBreak(older, line.id, rest, buckets)}
              facts={model ? factsLine(model) : ''}
              answer={answerSize(model)}
              slider={line.id === ALL ? slider : undefined}
            />
          </div>
        );
      })}
    </div>
  );
}
