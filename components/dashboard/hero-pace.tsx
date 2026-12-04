'use client';
// The hero's hour graphs, one beside each dial (1.63, JMe Oct 22: the dial indicators to the
// left of their respective plots; Andrew, Oct 6 round 3 had the dollars-per-hour line overlaid on
// the tokens one): tokens per hour for the tokens dial, $/h for the ¢/h dial, the last 60
// minutes across every session of this Mac on one time scale, a model switch marked where it
// happened. The $/h line is seeded from /api/pulse-history?scope=models (lib/hero-pace) and fed
// by each snapshot; the tokens line comes from the tokens meter's own readings
// (useHeroTraffic).
import { useEffect, useRef, useState } from 'react';
import { HeroLineGraph, switchedText, type HeroTraffic } from './hero-meters';
import type { EarningsPulseData } from '@/lib/earnings-pulse';
import {
  appendPoint,
  clippedRuns,
  mergeSeed,
  seedDue,
  seedRetry,
  switchMarks,
  tokensPerHourLabel,
  type SeedRecord,
  type TrafficPoint,
} from '@/lib/hero-traffic';
import {
  graphTop,
  loadPaceSeed,
  paceAvg,
  paceNow,
  paceOver,
  paceTop,
} from '@/lib/hero-pace';
import type { ClippedRun } from '@/lib/hero-traffic';

export type HeroPace = {
  rate: number | null;
  points: TrafficPoint[];
  scale: number;
  /** Runs above the top: a ▲ each at the top edge (beta 57). */
  clipped: ClippedRun[];
  /** The 'avg' line, 0…1 from the bottom; null without one. */
  avg: number | null;
};

export function useHeroPace(
  pulse: EarningsPulseData | undefined,
  paused: boolean,
  active: boolean,
  connected: boolean,
  /** The money ruler's top ($/h; lib/pulse-ruler): the ¢/h meter's end, the same for every
   * model and hour. null while this Mac has no ruler (the line then runs to the hour's peak). */
  rulerTop?: number | null,
  /** This Mac's average warm hour ($/h): the faint dashed 'avg' line. */
  rulerAvg?: number | null,
): HeroPace {
  const rate = paceNow(pulse, connected);
  const session = pulse?.sessionId ?? null;
  const [points, setPoints] = useState<TrafficPoint[]>([]);
  const seededAt = useRef<SeedRecord | null>(null);
  // An answer in flight is dropped only when the session changes or the graph unmounts.
  const scope = useRef<AbortController | null>(null);
  useEffect(() => {
    scope.current = new AbortController();
    return () => scope.current?.abort();
  }, [session]);
  useEffect(() => {
    if (!active || paused) return;
    const nowSeconds = Date.now() / 1000;
    if (!seedDue(seededAt.current, session, nowSeconds)) return;
    seededAt.current = { session, at: nowSeconds };
    const signal = scope.current?.signal;
    void loadPaceSeed(fetch, Math.floor(nowSeconds), signal).then((seed) => {
      if (signal?.aborted) return;
      if (!seed) {
        seededAt.current = seedRetry(session, nowSeconds);
        return;
      }
      setPoints((live) => mergeSeed(seed, live));
    });
  }, [active, paused, session, pulse?.at]);
  useEffect(() => {
    if (!pulse || paused || !connected) return;
    setPoints((all) => appendPoint(all, pulse.at, rate, undefined, pulse.models));
  }, [pulse, rate, paused, connected]);
  const end = pulse?.at ?? Date.now() / 1000;
  // One money ruler for the whole Mac (Andrew, Oct 7): the meter's own top, held by the card
  // (components/dashboard/earnings-pulse.tsx), never per model or per hour.
  const scale = paceTop(rulerTop, points, rate, end);
  const clipped = rulerTop != null ? paceOver(points, end, scale) : [];
  return { rate, points, scale, clipped, avg: paceAvg(rulerAvg, scale) };
}

/** "3 spikes above it", for a graph's title, or nothing. */
const spikesText = (count: number) =>
  count ? `, ${count} ${count === 1 ? 'spike' : 'spikes'} above it` : '';

/** The caption over a graph: its colour key and name, and the span it covers. */
function GraphCaption({ name }: { name: string }) {
  return (
    <p className="pulse-graph-caption" aria-hidden="true">
      <span>{name}</span>
      <small>last 60 min</small>
    </p>
  );
}

/** The ¢/h dial's plot: the same 60 minutes as the tokens plot, on the money ruler's scale
 * with its 'avg' line and ▲ runs above the top. */
export function HeroPaceGraph({
  traffic,
  pace,
  format,
  caption,
}: {
  traffic: HeroTraffic;
  pace: HeroPace;
  /** The ¢/h gauge's own unit (cents or dollars per hour), for the ticks. */
  format: (value: number) => string;
  /** Its name over the plot: "¢ per hour" or "$ per hour". */
  caption: string;
}) {
  const { end } = traffic;
  // The graph grows to fit a big model's hour; the meters keep the fixed tops (Andrew, Oct 10).
  const scale = graphTop(pace.scale, pace.points, pace.rate, end);
  const clipped = clippedRuns(pace.points, end, scale);
  const avgAt = pace.avg == null ? null : paceAvg(pace.avg * pace.scale, scale);
  const title = `Earnings over the last 60 minutes: up to ${format(scale)} per hour${spikesText(
    clipped.length,
  )}${switchedText(switchMarks(pace.points, end))}`;
  return (
    <div className="pulse-graph is-pace">
      <GraphCaption name={caption} />
      <HeroLineGraph
        title={title}
        scale={scale}
        format={format}
        points={pace.points}
        end={end}
        clipped={clipped}
        unit="per hour"
        tone="pace"
        overflow
        mark={
          avgAt == null
            ? null
            : {
                at: avgAt,
                label: 'avg',
                title: `Your Mac’s average warm hour: ${format(avgAt * scale)} per hour (last 7 days, all models)`,
              }
        }
      />
    </div>
  );
}

/** The tokens dial's plot. Its ticks name each model switch only on the ¢/h plot above it
 * (two graphs, one name). */
export function HeroTokensGraph({ traffic }: { traffic: HeroTraffic }) {
  const { points, end } = traffic;
  // The graph grows to fit a big model's hour; the meters keep the fixed tops (Andrew, Oct 10).
  const scale = graphTop(traffic.scale, points, traffic.rate, end);
  const clipped = clippedRuns(points, end, scale);
  const title = `Tokens over the last 60 minutes: up to ${tokensPerHourLabel(scale * 60, true)} per hour${spikesText(
    clipped.length,
  )}${switchedText(switchMarks(points, end))}`;
  return (
    <div className="pulse-graph is-tokens">
      <GraphCaption name="tokens / hour" />
      <HeroLineGraph
        title={title}
        scale={scale}
        format={(n) => tokensPerHourLabel(n * 60, true)}
        points={points}
        end={end}
        clipped={clipped}
        unit="tokens / hour"
        tone="tokens"
        labels={false}
      />
    </div>
  );
}
