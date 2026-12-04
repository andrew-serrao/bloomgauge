'use client';
// The hero's second meter, beside the ¢/h gauge (Andrew, Oct 6: "a good second indicator of
// request traffic"; round 4b: "two separate gauges next to each other", in tokens per hour):
// the readings (useHeroTraffic), the dial and its number (HeroTrafficMeter), and the hour
// graph each dial keeps beside it (HeroLineGraph; 1.63, JMe Oct 22: a dial sits left of its
// own plot), a model switch marked where it happened (lib/hero-traffic). The method sits
// behind the ⓘ; no small-print line.
import { useEffect, useId, useRef, useState, type CSSProperties } from 'react';
import { InfoTip } from './info-tip';
import { modelColor } from '@/lib/model-earnings';
import { modelLabel } from '@/lib/model-label';
import type { TrafficPulseData } from '@/lib/traffic-pulse';
import {
  appendPoint,
  clippedRuns,
  fixedTop,
  loadModelTops,
  loadTrafficSeed,
  dropVendor,
  gaugeFraction,
  graphNow,
  graphX,
  mergeSeed,
  modelSetKey,
  readStoredTops,
  seedDue,
  seedRetry,
  sparklinePath,
  switchLabels,
  switchMarks,
  tokensPerHourLabel,
  tokensPerMinute,
  topsDue,
  trafficState,
  writeStoredTops,
  SPARKLINE_SECONDS,
  TOP_RETRY_SECONDS,
  type ClippedRun,
  type SeedRecord,
  type StoredTops,
  type TrafficPoint,
} from '@/lib/hero-traffic';

const browserStorage = (): Storage | null => {
  try {
    return localStorage;
  } catch {
    return null;
  }
};

/** The graph's drawing space; the SVG stretches it to the column (strokes don't scale). */
const PLOT_W = 1000;
const PLOT_H = 1000;

/** What the tokens meter and the hour graph read: the live rate, the hour's points, the
 * gauge's scale and the rest, from one place so both draw the same readings. */
export type HeroTraffic = {
  rate: number | null;
  points: TrafficPoint[];
  scale: number;
  end: number;
  clipped: ClippedRun[];
  fraction: number | null;
  over: boolean;
  tick: string | null;
  state: string;
};

export function useHeroTraffic(
  traffic: TrafficPulseData | undefined,
  paused: boolean,
  active: boolean,
  connected: boolean,
): HeroTraffic {
  const rate = tokensPerMinute(traffic, connected);
  const session = traffic?.sessionId ?? null;
  const [points, setPoints] = useState<TrafficPoint[]>([]);
  // Each model's fixed top on this Mac (lib/hero-traffic loadModelTops: its last 30 days),
  // kept in the browser and read again once a day.
  const [tops, setTops] = useState<StoredTops | null>(() =>
    readStoredTops(browserStorage()),
  );
  const topsAt = useRef(0);
  const topsScope = useRef<AbortController | null>(null);
  useEffect(() => () => topsScope.current?.abort(), []);
  const seededAt = useRef<SeedRecord | null>(null);
  // An answer in flight is dropped only when the session changes or the meter unmounts:
  // never by the 3-second poll (adversary, Oct 6: a slow answer must still land).
  const scope = useRef<AbortController | null>(null);
  useEffect(() => {
    scope.current = new AbortController();
    return () => scope.current?.abort();
  }, [session]);
  // The last hour of the same readings across every session (scope=models: the collector
  // answers for this Mac's sessions, never a client-chosen one), once per session and every
  // few minutes, merged under the live readings. A switch never clears the line. The
  // attempt is recorded before the fetch, so a slow answer is not retried on the next poll;
  // a failed one is retried after SEED_RETRY_SECONDS, not every poll.
  useEffect(() => {
    if (!active || paused) return;
    const nowSeconds = Date.now() / 1000;
    if (!seedDue(seededAt.current, session, nowSeconds)) return;
    seededAt.current = { session, at: nowSeconds };
    const signal = scope.current?.signal;
    void loadTrafficSeed(fetch, Math.floor(nowSeconds), signal).then((seed) => {
      if (signal?.aborted) return;
      if (!seed) {
        seededAt.current = seedRetry(session, nowSeconds);
        return;
      }
      setPoints((live) => mergeSeed(seed, live));
    });
  }, [active, paused, session, traffic?.at]);
  // The tops: one 30-day read (10-hour requests, one after another) when none are kept or
  // they're a day old, never two at once, a failure retried after TOP_RETRY_SECONDS.
  useEffect(() => {
    if (!active || paused) return;
    const nowSeconds = Date.now() / 1000;
    if (!topsDue(tops, nowSeconds) || nowSeconds - topsAt.current < TOP_RETRY_SECONDS)
      return;
    topsAt.current = nowSeconds;
    topsScope.current = new AbortController();
    const signal = topsScope.current.signal;
    void loadModelTops(fetch, Math.floor(nowSeconds), signal).then((found) => {
      if (!found || signal.aborted) return;
      const value = { at: nowSeconds, tops: found };
      writeStoredTops(browserStorage(), value);
      setTops(value);
    });
  }, [active, paused, tops, traffic?.at]);
  useEffect(() => {
    if (!traffic || paused || !connected) return;
    setPoints((all) => appendPoint(all, traffic.at, rate, undefined, traffic.models));
  }, [traffic, rate, paused, connected]);
  const end = traffic?.at ?? Date.now() / 1000;
  // The top is fixed for the session (Andrew, Oct 7): set when the serving model(s) change,
  // and once more when this Mac's own tops first arrive in place of the nominal one; a daily
  // re-read lands at the next model change, never under the needle.
  const modelsKey = modelSetKey(traffic?.models);
  const held = useRef<{ key: string; top: number; own: boolean } | null>(null);
  if (
    !held.current ||
    held.current.key !== modelsKey ||
    (!held.current.own && tops != null)
  )
    held.current = {
      key: modelsKey,
      top: fixedTop(traffic?.models, tops?.tops),
      own: tops != null,
    };
  const scale = held.current.top;
  const fraction = gaugeFraction(rate, scale);
  // Above the top: the needle pinned at the end, a ▲ beside it and over the graph.
  const over = rate != null && rate > scale;
  const clipped = clippedRuns(points, end, scale);
  // The pulse: the counter moved (a new 60 s window end), while live and in view.
  const window = traffic?.windows['60'];
  const tick =
    active && !paused && rate != null && rate > 0 && window
      ? `${window.outputTokens}`
      : null;
  const state = trafficState(traffic, connected, paused);
  return { rate, points, scale, end, clipped, fraction, over, tick, state };
}

/** The tokens-per-hour gauge beside the ¢/h one (Andrew, Oct 6 round 4b: "two separate
 * gauges next to each other", per hour): the same dial family (arc, needle, a pulse on each
 * new reading), on the serving model's fixed top, the number and its ⓘ under it. */
export function HeroTrafficMeter({ meter }: { meter: HeroTraffic }) {
  const { rate, scale, fraction, over, tick, state } = meter;
  const perHour = rate == null ? null : rate * 60;
  const top = tokensPerHourLabel(scale * 60, true);
  return (
    <div className="pulse-side-meter" data-live={rate != null || undefined}>
      <svg
        className="pulse-gauge pulse-tokens-gauge"
        viewBox="0 0 300 172"
        role="img"
        aria-label={
          perHour == null
            ? 'Tokens per hour unavailable'
            : `${tokensPerHourLabel(perHour)} tokens per hour on a gauge to ${top}${over ? ', over its end' : ''}`
        }
      >
        <path
          className="pulse-arc-track"
          d="M 32 142 A 118 118 0 0 1 268 142"
          pathLength="100"
        />
        <path
          className="pulse-arc-value"
          d="M 32 142 A 118 118 0 0 1 268 142"
          pathLength="100"
          strokeDasharray={`${(fraction ?? 0) * 100} 100`}
        />
        {/* The pulse: a glow along the arc on each new reading (remounted by its key), as
            the credits pulse on the ¢/h side; the needle keeps its own smooth sweep. */}
        {tick && (
          <path
            key={tick}
            className="pulse-arc-ping"
            d="M 32 142 A 118 118 0 0 1 268 142"
            pathLength="100"
            strokeDasharray={`${(fraction ?? 0) * 100} 100`}
          />
        )}
        {Array.from({ length: 21 }, (_, i) => {
          const angle = Math.PI - (i / 20) * Math.PI;
          return (
            <line
              key={i}
              x1={150 + Math.cos(angle) * 100}
              y1={142 - Math.sin(angle) * 100}
              x2={150 + Math.cos(angle) * (i % 5 === 0 ? 88 : 94)}
              y2={142 - Math.sin(angle) * (i % 5 === 0 ? 88 : 94)}
              className="pulse-tick"
            />
          );
        })}
        <line
          x1="150"
          y1="142"
          x2="56"
          y2="142"
          className={`pulse-needle ${fraction == null ? 'inactive' : ''}`}
          style={{ transform: `rotate(${(fraction ?? 0) * 180}deg)` }}
        />
        <circle cx="150" cy="142" r="6" fill="currentColor" />
        <text x="30" y="167" textAnchor="middle">
          0
        </text>
        <text x="150" y="75" textAnchor="middle" className="pulse-reference-mark">
          {tokensPerHourLabel((scale * 60) / 2, true)}
        </text>
        <text x="267" y="167" textAnchor="middle">
          {top}
        </text>
        {over && (
          <text x="268" y="118" textAnchor="middle" className="pulse-gauge-over">
            ▲
          </text>
        )}
      </svg>
      <div className="pulse-side-reading">
        <strong
          key={tick ?? 'still'}
          className={tick ? 'pulse-tokens-tick' : ''}
          data-glow={tick && perHour != null ? tokensPerHourLabel(perHour) : undefined}
        >
          {perHour == null ? '—' : tokensPerHourLabel(perHour)}
        </strong>
        <span>tokens / hour</span>
        <InfoTip label="About tokens per hour">
          <p>
            Output tokens this Mac generated over the last 60 seconds, as
            tokens per hour, from the provider’s own counters (they update about every
            3 seconds). The gauge has a fixed end for the serving model: about the
            most it has done on this Mac over the last 30 days (its busiest 1% of
            minutes), rounded up. A reading above it holds the needle at the end
            with a ▲; the number stays exact. The graph below is the last 60 minutes of the same
            reading across every model this Mac served, with earnings per hour
            beside it; a model switch is marked where it happened, and the lines
            keep going. Tokens are work served, not confirmed earnings; More →
            Throughput has the full chart.
          </p>
        </InfoTip>
      </div>
      {/* Only when there is something to say: live, the number and its unit are enough. */}
      {state !== 'Output tokens' && (
        <span className="pulse-side-state">{state}</span>
      )}
    </div>
  );
}

/** ", model switched N times" for a graph's title, or nothing. */
export function switchedText(marks: readonly { at: number }[]): string {
  return marks.length
    ? `, model switched ${marks.length} ${marks.length === 1 ? 'time' : 'times'}`
    : '';
}

/**
 * One dial's hour graph (1.63, JMe Oct 22: "the dial indicators to the left of their respective
 * plots"; Andrew, Oct 6 round 3 had the two lines overlaid on one plot, which left no plot
 * belonging to a dial): ticks at 0, half and the top; the last 60 minutes, the same for every
 * graph so two stacked graphs line up in time; a model switch marked where it happened (named
 * only where `labels`); the current value dotted; a ▲ where a run of readings went above the
 * top. `tone` colours it as its dial: tokens blue, the ¢/h line green.
 */
/** A faint dashed line across the plot, 0…1 from the bottom, with its small label ('avg'). */
export type GraphMark = { at: number; label: string; title: string };

export function HeroLineGraph({
  title,
  scale,
  format,
  points,
  end,
  clipped = [],
  unit,
  tone,
  overflow = false,
  mark = null,
  labels = true,
}: {
  title: string;
  scale: number;
  /** A tick's label for a value on this graph's scale. */
  format: (value: number) => string;
  points: readonly TrafficPoint[];
  end: number;
  /** Runs above the top, each marked by a small ▲. */
  clipped?: readonly ClippedRun[];
  unit: string;
  tone: 'tokens' | 'pace';
  /** Beta 57, the ¢/h line: a reading above the top runs out of the plot (clipped to it)
   * instead of running flat along the top edge. */
  overflow?: boolean;
  mark?: GraphMark | null;
  /** Name each model switch beside its tick; one graph of a pair does, the other keeps ticks. */
  labels?: boolean;
}) {
  const line = sparklinePath(
    points,
    PLOT_W,
    PLOT_H,
    end,
    SPARKLINE_SECONDS,
    scale,
    overflow,
  );
  const marks = switchMarks(points, end);
  const now = graphNow(points, end, scale);
  const clipId = `pulse-plot-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const average = mark && mark.at > 0 && mark.at < 1 ? mark : null;
  return (
    <div
      className={`pulse-traffic-graph is-${tone}`}
      role="img"
      aria-label={title}
    >
      <div className="pulse-traffic-axis-y" aria-hidden="true">
        <span>{format(scale)}</span>
        <span>{format(scale / 2)}</span>
        <span>0</span>
      </div>
      <div className="pulse-traffic-plot">
        <svg
          viewBox={`0 0 ${PLOT_W} ${PLOT_H}`}
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <line
            className="pulse-traffic-grid"
            x1="0"
            y1={PLOT_H / 2}
            x2={PLOT_W}
            y2={PLOT_H / 2}
          />
          <line
            className="pulse-traffic-grid"
            x1="0"
            y1="1"
            x2={PLOT_W}
            y2="1"
          />
          {marks.map((switched) => {
            const x = graphX(switched.at, end);
            return x == null ? null : (
              <line
                key={switched.at}
                className="pulse-traffic-switch"
                x1={(x / 100) * PLOT_W}
                y1="0"
                x2={(x / 100) * PLOT_W}
                y2={PLOT_H}
                style={{ stroke: modelColor(switched.models[0]) }}
              />
            );
          })}
          {average && (
            <line
              className="pulse-traffic-avg"
              x1="0"
              y1={(1 - average.at) * PLOT_H}
              x2={PLOT_W}
              y2={(1 - average.at) * PLOT_H}
            />
          )}
          {overflow && (
            <clipPath id={clipId}>
              <rect x="0" y="0" width={PLOT_W} height={PLOT_H} />
            </clipPath>
          )}
          {line.d && (
            <path
              className="pulse-traffic-line"
              d={line.d}
              clipPath={overflow ? `url(#${clipId})` : undefined}
            />
          )}
        </svg>
        {average && (
          <span
            className="pulse-traffic-avg-label"
            style={{ top: `${(1 - average.at) * 100}%` }}
            title={average.title}
          >
            {average.label}
          </span>
        )}
        {labels &&
          switchLabels(marks, end).map((label) => (
            <span
              key={label.at}
              className="pulse-traffic-switch-label"
              style={
                {
                  left: `${label.x}%`,
                  top: `${2 + label.row * 12}px`,
                  color: modelColor(label.models[0]),
                  // Past the middle, the name hangs to the left of its tick.
                  '--side': label.x > 55 ? '-100%' : '0%',
                } as CSSProperties
              }
            >
              {/* One name per model (lib/model-label.ts), size kept: "Gemma 4 26B". */}
              {label.models.map((m) => dropVendor(modelLabel(m))).join(' + ')}
            </span>
          ))}
        {clipped.map((run) => (
          <span
            key={run.x}
            className="pulse-traffic-over"
            style={{ left: `${run.x}%` }}
            title={`${format(run.peak)} ${unit}`}
          >
            ▲
          </span>
        ))}
        {now && (
          <span
            className="pulse-traffic-now"
            style={{ left: `${now.x}%`, top: `${now.y}%` }}
          />
        )}
      </div>
      <div className="pulse-traffic-axis-x" aria-hidden="true">
        <span>-60 m</span>
        <span>-30 m</span>
        <span>now</span>
      </div>
    </div>
  );
}
