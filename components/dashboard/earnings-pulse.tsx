'use client';
import { pausedReason } from '@/lib/optimizer-manager';
import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { Activity, ArrowLeftRight, ChevronDown, Sparkles } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Choice, age, money, num, shortModel } from './shared';
import { PulseHourlyBars } from './pulse-hourly-bars';
import { PulseDayOutlook } from './pulse-day-outlook';
import type { Monitor } from './widgets';
import { useAppNavigation } from './app-navigation';
import { PulseRunIndicator } from './pulse-run-indicator';
import { ModelLines } from './model-lines';
import { PulseWindowChoice } from './pulse-window-choice';
import { AutopilotCard } from './autopilot-card';
import type { RunSession } from '@/lib/pulse-run-status';
import { InfoTip } from './info-tip';
import { modelLoadNow, useDemandHistory } from './demand-history';
import { useHourlyLoads } from './use-hourly-loads';
import { pressureText } from '@/lib/pay-zones';
import { timesUsual } from '@/lib/glossary';
import { HeroTrafficMeter, useHeroTraffic } from './hero-meters';
import { HeroPaceGraph, HeroTokensGraph, useHeroPace } from './hero-pace';
import type { TrafficPulseData } from '@/lib/traffic-pulse';
import type { Forecast } from './forecast';
import { modelColor } from '@/lib/model-earnings';
import { readServingNow, servingTitle } from '@/lib/serving-now';
import { StuckRequest } from './stuck-request';
import { StatusLight } from './status-light';
import { useLiveStatus } from './use-live-status';
import { usePageVisible } from '@/lib/use-page-visibility';
import { earningsTone, earningsToneLabel } from '@/lib/daily-earnings';
import { useEarningsTiers } from './daily-earnings';
import { creditSortOptions, sortedPulseCredits } from '@/lib/credit-history';
import {
  creditArrivals,
  creditBursts,
  paceCents,
  paceUnitKey,
  pulseComparison,
  pulseBenchmarkView,
  pulseDemandView,
  pulseLoadTitle,
  pulseReference,
  PULSE_LOAD_TOP,
  pulseSettled,
  pulseRateText,
  pulseWindowAbout,
  pulseWindowKey,
  pulseWindowTag,
  pulseWindowText,
  readPaceUnit,
  readPulseWindow,
  savePulseWindow,
  type EarningsPulseData,
  type PaceUnit,
  type PulseCursor,
  type PulseWindow,
} from '@/lib/earnings-pulse';
import {
  normalLine,
  pulseRuler,
  readPulseRuler,
  rulerAbout,
  rulerDial,
  type PulseRuler,
} from '@/lib/pulse-ruler';
import { pulseLearning } from '@/lib/pulse-learning';
import { ratioText } from '@/lib/glossary';

/** The ¢/h dial's arc from `from` to `to` (0…1 of its top): the track's own circle. */
function arcPath(from: number, to: number) {
  const at = (f: number) => {
    const angle = Math.PI * (1 - f);
    return `${(150 + Math.cos(angle) * 118).toFixed(2)} ${(142 - Math.sin(angle) * 118).toFixed(2)}`;
  };
  return `M ${at(from)} A 118 118 0 0 1 ${at(to)}`;
}

/** The status light above the model (Andrew Oct 21): the one status, explained on hover. */
function LiveStatusLight({
  serving,
  at,
  active,
}: {
  serving: unknown;
  at?: number;
  active: boolean;
}) {
  const status = useLiveStatus({ active, serving, at });
  return <StatusLight compact status={status} />;
}

export function EarningsPulse({
  pulse,
  paused,
  active: viewActive = true,
  connected,
  outlookConnected = connected,
  forecast,
  earningsUpdatedAt,
  earningsStatus,
  session,
  monitor,
  at,
  serving,
  settingUp = false,
  device,
  extra,
  traffic,
  tracking,
}: {
  /** The snapshot's provider.tracking: per-model lines and Re-check (59). */
  tracking?: unknown;
  pulse?: EarningsPulseData;
  /** The snapshot's traffic reading (More → Activity's): the hero's second meter. */
  traffic?: TrafficPulseData;
  paused: boolean;
  active?: boolean;
  connected: boolean;
  /** Your earning days' own rule, so today's estimate reads the same in both places. */
  outlookConnected?: boolean;
  forecast?: Forecast;
  earningsUpdatedAt?: number | null;
  earningsStatus?: string;
  session?: RunSession | null;
  monitor?: Monitor;
  at?: number;
  /** The snapshot's provider.servingNow (native/serving_now.py): a request in flight now. */
  serving?: unknown;
  /** The Darkbloom setup card shows: "Not serving yet", not an alarm. */
  settingUp?: boolean;
  /** "This Mac · Apple M5 Pro": the hero's header carries it on Overview. */
  device?: string;
  /** A card shown under the Dollars per hour bars (1.64: Your earning days). */
  extra?: ReactNode;
}) {
  const navigation = useAppNavigation();
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [creditsOpen, setCreditsOpen] = useState(false);
  const [creditSort, setCreditSort] = useState('newest');
  const [creditLimit, setCreditLimit] = useState('5');
  const detailsId = useId();
  // BloomGauge's pace everywhere is the steady 30-minute confirmed window (JMe, Oct 3: five
  // minutes read 3× his hour when long requests finished together). Shorter or longer windows
  // are a per-device choice, set by the small control under the meter (Andrew, Oct 7; 1.62
  // polish: Pulse settings no longer repeat it).
  const [windowSeconds, setWindowSeconds] = useState<PulseWindow>(() => {
    try {
      return readPulseWindow(localStorage.getItem(pulseWindowKey));
    } catch {
      return readPulseWindow(null);
    }
  });
  const choosePulseWindow = (value: string) => {
    let storage: Storage | null = null;
    try {
      storage = localStorage;
    } catch {}
    setWindowSeconds(savePulseWindow(value, storage));
  };
  const [comparisonMode, setComparisonMode] = useState('history');
  const [referenceUsd, setReferenceUsd] = useState('');
  const [paceUnit, setPaceUnit] = useState<PaceUnit>(() => {
    try {
      return readPaceUnit(localStorage.getItem(paceUnitKey));
    } catch {
      return 'cents';
    }
  });
  const choosePaceUnit = (value: string) => {
    const next = readPaceUnit(value);
    setPaceUnit(next);
    try {
      localStorage.setItem(paceUnitKey, next);
    } catch {}
  };
  const pace = (n: number | null | undefined) =>
    paceUnit === 'cents' ? paceCents(n) : money(n);
  // The hour graph's right-hand ticks: whole cents ("20¢"), not "20.00¢".
  const paceTick = (n: number) =>
    paceUnit === 'cents'
      ? `${num(n * 100, Number.isInteger(Math.round(n * 1000) / 10) ? 0 : 1)}¢`
      : money(n);
  const visible = usePageVisible();
  // The hour graph's two lines (Andrew, Oct 6 round 3): the tokens meter's readings and
  // the 60 s pace, both kept here so the gauges and the one graph read the same points.
  const trafficMeter = useHeroTraffic(traffic, paused, viewActive && visible, connected);
  const [bursts, setBursts] = useState<ReturnType<typeof creditBursts>>([]);
  const cursor = useRef<PulseCursor | null>(null);
  useEffect(() => {
    if (!pulse) return;
    const active =
      viewActive && !paused && connected && visible && pulse.status === 'live';
    const next = creditArrivals(cursor.current, pulse, active);
    cursor.current = next.cursor;
    if (!active || next.reset) setBursts([]);
    else if (next.events.length) setBursts(creditBursts(next.events));
  }, [pulse, paused, connected, visible, viewActive]);
  useEffect(() => {
    if (!bursts.length) return;
    const timer = setTimeout(() => setBursts([]), 8000);
    return () => clearTimeout(timer);
  }, [bursts]);

  const window = pulse?.windows[windowSeconds];
  const active = connected && pulse?.status === 'live';
  const rate = active ? window?.ratePerHour : null;
  // The model's own history is no longer the meter's scale (beta 57); it still tells the Load
  // line whether low pay with usual load points at routing (pulseDemandView), and a typed
  // reference still gives the line under the meter its ×.
  const historical = pulse?.baseline?.ratePerHour;
  const basis = pulseReference(comparisonMode, historical, referenceUsd);
  const reference = basis.value;
  // A long window early in a session holds a few minutes: no word until it settles.
  const settled = pulseSettled(windowSeconds, window?.seconds);
  const comparison =
    reference == null || !settled ? null : pulseComparison(rate, reference);
  const windowText = pulseWindowText(windowSeconds, window);
  // Now ¢/h is the 30 minutes everywhere; another window labels the number with itself
  // ("per hour · 5 min", the chip's words), never "Now".
  const windowTag = pulseWindowTag(windowSeconds);
  // One money ruler for the whole Mac (Andrew, Oct 7): this Mac's own last 7 days, every model,
  // the same for every model, hour and window (lib/pulse-ruler). The words read the live levels,
  // as Model demand does; the top is held for the session and the day, so a 10-minute refresh
  // of the ruler never moves the scale under the needle.
  const liveRuler = pulseRuler(pulse?.ruler);
  const topKey = `${pulse?.sessionId ?? ''}:${new Date((pulse?.at ?? 0) * 1000).toDateString()}:${liveRuler.source}`;
  const [heldTop, setHeldTop] = useState(() => ({ key: topKey, top: liveRuler.top }));
  if (heldTop.key !== topKey) setHeldTop({ key: topKey, top: liveRuler.top });
  const ruler: PulseRuler = {
    ...liveRuler,
    top: heldTop.key === topKey ? heldTop.top : liveRuler.top,
  };
  // The hour graph's ¢/h line runs to the same top, with the same 'avg'.
  const paceLine = useHeroPace(
    pulse,
    paused,
    viewActive && visible,
    connected,
    ruler.top,
    ruler.avg,
  );
  // The needle, its color and word depend only on the ¢/h against the ruler, never on time of
  // day; above the top it stays at the end with a ▲ and the number stays exact. Without a
  // ruler yet the meter shares the graph's own top and has no word.
  const dial = rulerDial(rate, { ...ruler, top: paceLine.scale }, settled);
  // Time of day is words only (Andrew, Oct 7): "2.3× normal for 5 PM", or a typed reference's ×.
  const lineUnder = (mobile: boolean) =>
    comparisonMode === 'reference'
      ? comparison
        ? `${ratioText(comparison.ratio)} ${mobile ? 'reference' : 'your reference'}`
        : null
      : settled
        ? normalLine(rate, pulse?.ruler, mobile)
        : null;
  const underDesktop = lineUnder(false);
  const underMobile = lineUnder(true);
  // One color for the needle and the big number: the hour graph's ¢ line (PULSE_COLOR).
  const color = dial.color;
  // A long request pays only when it finishes: while one runs, a $0 pace says so instead of
  // reading as stuck (benb, Oct 2).
  const working = active && !rate ? readServingNow(serving) : null;
  // The word: Quiet, Fair, Good, Great or On fire on this Mac's own scale (Model demand's
  // words); none while a long window settles or before the Mac has a scale.
  const rating = working
    ? servingTitle(working, at ?? pulse?.at ?? working.since)
    : rate == null
      ? 'Waiting'
      : (dial.label ??
        (!settled ? 'Settling in' : 'Learning your Mac’s scale'));
  const zoneChip = !working && rate != null && dial.label ? dial.chip : null;
  // Where the word's scale comes from and when it becomes this Mac's own: chips while it is
  // learning (lib/pulse-learning), none once the Mac has its own scale.
  const learning = pulseLearning({
    ruler,
    known: readPulseRuler(pulse?.ruler)?.gemma != null,
    live: rate != null && !working,
    settled,
    warmSeconds: window?.seconds,
    rated: !!zoneChip,
  });
  // Load for the serving model: the Model demand card's own reading (same history, same
  // usual at this hour), so Overview shows one Load number (glossary, Andrew Oct 6). A pair has
  // no single Load, as before.
  const loadModel = pulse?.models.length === 1 ? pulse.models[0] : null;
  const loadOn = !!loadModel && connected && viewActive && visible;
  const loadDay = useDemandHistory(loadModel ? '24h' : null, 60000, paused, loadOn);
  const loadWeek = useDemandHistory(
    loadModel ? '7d' : null,
    30 * 60000,
    paused,
    loadOn,
  );
  // Until this Mac has a week of its own readings, the usual at this hour comes from the
  // network's hourly series (the one Model demand reads, shared with it), so "× usual" shows
  // from the first minute (lib/model-load.ts). A Mac with its own week goes by its own.
  const hourly = useHourlyLoads(paused, loadOn);
  const loadNow = connected
    ? modelLoadNow(loadDay.data, loadWeek.data, loadModel, hourly)
    : null;
  const demand = connected
    ? pulseDemandView(
        loadNow,
        PULSE_LOAD_TOP,
        basis.routing ? comparison?.ratio : null,
        at ?? pulse?.at ?? Date.now() / 1000,
      )
    : null;
  // "Load 0.14 · 0.5× usual" (glossary: Load and ×usual, the card's number format).
  const loadText = demand ? `Load ${pressureText(demand.load)}` : '';
  const usualText =
    demand?.ratio != null ? timesUsual(demand.ratio) : null;
  const loadHint =
    demand?.hint === 'routing'
      ? `Load is ${usualText}, but pay is low. Work may not be reaching this Mac.`
      : demand?.hint === 'low'
        ? `Load is ${usualText}, which explains the lower ¢/h.`
        : null;
  const peers = connected
    ? pulseBenchmarkView(pulse?.peers, pulse?.at ?? 0, pulse?.models ?? [])
    : null;
  const hourEstimateReady =
    connected &&
    forecast?.earnings.status === 'ready' &&
    Number.isFinite(forecast.earnings.projected);
  const tiers = useEarningsTiers(viewActive && hourEstimateReady);
  const hourTone = earningsTone(
    hourEstimateReady ? forecast?.earnings.projected : null,
    forecast ? (forecast.hourEnd - forecast.hourStart) / 3600 : 1,
    tiers,
  );
  const recent = sortedPulseCredits(pulse?.events ?? [], creditSort).slice(
    0,
    Number(creditLimit),
  );
  const state = paused
    ? 'View paused'
    : !connected || pulse?.status === 'stale'
      ? 'Waiting for fresh credits'
      : pulse?.status === 'offline'
        ? 'Session ended'
        : pulse?.status === 'paused'
          ? `Statistics paused · ${pausedReason(pulse.detail) ?? (pulse.reporting && !pulse.reporting.counting ? pausedReason(pulse.reporting.detail) : null) ?? 'model not ready'}`
          : pulse?.status === 'unmatched'
            ? 'Matching this Mac'
            : working
              ? 'Paid when it finishes'
              : rate == null
                ? 'Building a ¢/h reading'
                : rate === 0
                  ? 'No credits in this window'
                  : 'Credits flowing';
  return (
    <section
      className={`panel earnings-pulse-panel${detailsOpen ? ' pulse-expanded' : ''}`}
      aria-label="Live earnings pulse"
    >
      <div className="panel-heading pulse-hero-heading">
        <div>
          <div className="eyebrow">EARNINGS / PULSE</div>
          {device && <span className="pulse-hero-device">{device}</span>}
        </div>
        {/* 1.62 polish: no corner balance or Model controls link here. The glance above has
            Balance and its own link to Control → Now. */}
      </div>
      <PulseRunIndicator
        session={session}
        active={viewActive && visible}
        paused={paused}
        connected={connected}
        reporting={pulse?.reporting}
      />
      {connected && <ModelLines tracking={tracking} />}
      <AutopilotCard compact />
      <div className="pulse-layout with-hourly">
        <div
          className="pulse-instrument"
          style={{ '--pulse-color': color } as CSSProperties}
        >
          <div
            className={`pulse-burst-layer ${paused || !viewActive || !visible ? 'motion-paused' : ''}`}
            aria-hidden="true"
          >
            {bursts.map((credit, index) => (
              <span
                key={`${credit.id}:${credit.receivedAt}`}
                className="pulse-credit-burst"
                style={
                  {
                    color:
                      credit.count > 1
                        ? 'var(--c-82efb5)'
                        : modelColor(credit.model),
                    '--delay': `${index * 0.35}s`,
                    '--lane': `${8 + (index % 3) * 22}%`,
                  } as CSSProperties
                }
              >
                +{money(credit.microUsd / 1e6)}
                {credit.count > 1 ? ` · ${credit.count} credits` : ''}
              </span>
            ))}
            {!!bursts.length && (
              <span className="pulse-reduced-credit">
                +
                {money(
                  bursts.reduce((total, credit) => total + credit.microUsd, 0) /
                    1e6,
                )}
              </span>
            )}
          </div>
          {/* One row above both dials (1.63, JMe Oct 22): who is serving is the Mac's, not the
              ¢/h dial's, so the two dials start on the same line. The one status first, a dot
              and a line in a fixed slot so nothing shifts; its explanation shows on hover or
              tap (1.62.2, Andrew Oct 21). */}
          <div className="pulse-now">
            <LiveStatusLight
              serving={serving}
              at={at ?? pulse?.at}
              active={viewActive && visible}
            />
            <p
              className={`pulse-serving${pulse?.models.length ? '' : ' is-empty'}`}
              aria-live="polite"
            >
              {/* The status light beside this already says Serving; the visible label repeated it
                  ("Serving SERVING Gemma"), so it is for screen readers only (Andrew, Nov 2). */}
              <span className="sr-only">
                {pulse?.models.length === 2 ? 'Serving pair' : 'Serving'}
              </span>
              {pulse?.models.length ? (
                pulse.models.map((m) => (
                  <strong key={m}>
                    <i
                      style={{ background: modelColor(m) }}
                      aria-hidden="true"
                    />
                    {shortModel(m)}
                  </strong>
                ))
              ) : (
                <strong>{connected ? 'No model serving' : 'Checking…'}</strong>
              )}
            </p>
          </div>
          <div className="pulse-meter">
            <svg
              className="pulse-gauge"
              viewBox="0 0 300 172"
              role="img"
              aria-label={
                (rate == null
                  ? 'Now unavailable'
                  : `${pulseRateText(windowSeconds, pace(rate))}; ${rating.toLowerCase()} on a 0 to ${paceTick(paceLine.scale)} scale${dial.over ? ', past its end' : ''}${underDesktop ? `; ${underDesktop}` : ''}`) +
                (demand
                  ? `. ${loadText}${usualText ? ` · ${usualText}` : ''}`
                  : '')
              }
            >
              {demand && (
                <>
                  <path
                    className="pulse-demand-track"
                    d="M 18 142 A 132 132 0 0 1 282 142"
                    pathLength="100"
                  />
                  {demand.fraction != null && (
                    <path
                      className="pulse-demand-value"
                      d="M 18 142 A 132 132 0 0 1 282 142"
                      pathLength="100"
                      strokeDasharray={`${demand.fraction * 100} 100`}
                    />
                  )}
                </>
              )}
              {/* The arc is Model demand's zone bar, curved (Andrew, Oct 7 19:1x: the colours
                  "should match"): each zone's range on this Mac's scale in the bar's own
                  segment colours; the needle marks the reading. Before the Mac has a scale,
                  the plain track. */}
              {dial.bands.length ? (
                <g className="pulse-zone-arc">
                  {dial.bands.map((band) => (
                    <path
                      key={band.zone}
                      className="pulse-zone-band"
                      data-zone={band.zone}
                      d={arcPath(band.from, band.to)}
                      style={{ stroke: band.color }}
                    />
                  ))}
                  {/* Round ends, as the bar's: half a stroke past each end. */}
                  <circle
                    cx="32"
                    cy="142"
                    r="5"
                    style={{ fill: dial.bands[0].color }}
                  />
                  <circle
                    cx="268"
                    cy="142"
                    r="5"
                    style={{ fill: dial.bands[dial.bands.length - 1].color }}
                  />
                </g>
              ) : (
                <path
                  className="pulse-arc-track"
                  d="M 32 142 A 118 118 0 0 1 268 142"
                  pathLength="100"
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
                className={`pulse-needle ${rate == null ? 'inactive' : ''}`}
                style={{
                  transform: `rotate(${dial.fraction * 180}deg)`,
                }}
              />
              {/* This Mac's average warm hour on the same scale (beta 57): a small tick
                  across the arc; its word only where it can't meet the middle label. */}
              {dial.avg != null && (
                <g className="pulse-avg">
                  <line
                    x1={150 + Math.cos(Math.PI * (1 - dial.avg)) * 108}
                    y1={142 - Math.sin(Math.PI * (1 - dial.avg)) * 108}
                    x2={150 + Math.cos(Math.PI * (1 - dial.avg)) * 128}
                    y2={142 - Math.sin(Math.PI * (1 - dial.avg)) * 128}
                    className="pulse-avg-tick"
                  />
                  {Math.abs(dial.avg - 0.5) > 0.12 && (
                    <text
                      x={150 + Math.cos(Math.PI * (1 - dial.avg)) * 74}
                      y={146 - Math.sin(Math.PI * (1 - dial.avg)) * 74}
                      textAnchor="middle"
                      className="pulse-avg-mark"
                    >
                      avg
                    </text>
                  )}
                </g>
              )}
              <circle cx="150" cy="142" r="6" fill="currentColor" />
              <text x="30" y="167" textAnchor="middle">
                0
              </text>
              {/* One money scale for the whole Mac (Andrew, Oct 7): ¢ ticks, the same for
                  every model, hour and window. */}
              <text
                x="150"
                y="75"
                textAnchor="middle"
                className="pulse-reference-mark"
              >
                {paceTick(paceLine.scale / 2)}
              </text>
              <text x="267" y="167" textAnchor="middle">
                {paceTick(paceLine.scale)}
              </text>
              {dial.over && (
                <text
                  x="268"
                  y="118"
                  textAnchor="middle"
                  className="pulse-gauge-over"
                >
                  ▲
                </text>
              )}
            </svg>
            <button
              type="button"
              className="pulse-rate"
              onClick={() =>
                choosePaceUnit(paceUnit === 'cents' ? 'dollars' : 'cents')
              }
              title={`Show in ${paceUnit === 'cents' ? 'dollars' : 'cents'} per hour`}
              aria-label={`${rate == null ? 'Now unavailable' : pulseRateText(windowSeconds, pace(rate))}. Show in ${paceUnit === 'cents' ? 'dollars' : 'cents'}`}
            >
              <strong>{rate == null ? '—' : pace(rate)}</strong>
              <span>
                per hour{windowTag ? ` · ${windowTag}` : ''}
                <ArrowLeftRight size={14} aria-hidden="true" />
              </span>
            </button>
            {/* The word in Model demand's chip; On fire in Great's chip with its own word. Any
                other state (waiting, settling in, a request running) stays plain text. */}
            <p className={`pulse-intensity${zoneChip ? '' : ' is-state'}`}>
              {zoneChip ? (
                <span
                  className="pay-zone-chip"
                  data-zone={zoneChip}
                  data-pulse-zone={dial.zone ?? undefined}
                >
                  {rating}
                </span>
              ) : (
                rating
              )}
            </p>
            {learning.length > 0 && (
              <div className="pulse-scale-chips">
                {learning.map((chip) => (
                  <span
                    key={chip.id}
                    className="pulse-scale-chip"
                    data-kind={chip.kind}
                  >
                    {chip.text}
                  </span>
                ))}
              </div>
            )}
            {/* Time of day as words only (Andrew, Oct 7): "2.3× normal for 5 PM". */}
            <div className="pulse-comparison pulse-comparison-meter">
              <span className="pulse-desktop-copy">
                {underDesktop ?? (windowTag ? `${windowTag} avg` : 'Now')}
              </span>
              <span className="pulse-mobile-copy">
                {underMobile ?? (windowTag ? `${windowTag} avg` : 'Now')}
              </span>
              {/* Everything that explained the pace is one tap away (TRIM-UI). */}
              <InfoTip label="About Now ¢/h" className="align-start">
                <p>{pulseWindowAbout(windowSeconds)}</p>
                <p>
                  {windowText.desktop}
                  {window && window.seconds > 0
                    ? ` · through ${new Date(window.end * 1000).toLocaleTimeString()}`
                    : ''}
                  . Confirmed inference credits only; Darkbloom pays a request
                  when it finishes.
                </p>
                <p>{rulerAbout(ruler, pace)}</p>
                {loadHint && <p>{loadHint}</p>}
                {peers && (
                  <p data-tone={peers.tone} className="pulse-peers">
                    Macs like yours
                    {peers.percentile && (
                      <>
                        : <strong>{peers.percentile}</strong>
                      </>
                    )}{' '}
                    · {peers.requests} ({peers.peers})
                    {peers.usdPerHour != null &&
                      peers.peerUsdPerHour != null && (
                        <span>
                          {' '}
                          · ≈{pace(peers.usdPerHour)} vs{' '}
                          {pace(peers.peerUsdPerHour)}/h
                        </span>
                      )}
                    {peers.title ? `. ${peers.title}` : ''}
                  </p>
                )}
                <p>
                  {pulse?.sessionId ? `Session ${pulse.sessionId} · ` : ''}
                  All models + rewards ·{' '}
                  {paused
                    ? 'view paused'
                    : `${connected && earningsStatus === 'ok' ? 'synced' : 'saved'} ${age(earningsUpdatedAt, pulse?.at ?? Date.now() / 1000)}`}
                  {hourEstimateReady && tiers
                    ? `. This hour: ${earningsToneLabel[hourTone]} on this Mac’s daily scale (good ≈${money(tiers.green / 24)}, great ≈${money(tiers.purple / 24)}, outstanding ≈${money(tiers.gold / 24)} per hour).`
                    : ''}
                </p>
              </InfoTip>
            </div>
            {/* Which window Now ¢/h averages, one tap to change (Andrew, Oct 7): the small
                "30 min avg" label under the meter is the control. */}
            <PulseWindowChoice
              value={windowSeconds}
              onChange={choosePulseWindow}
            />
            {demand && (
              <p
                className="pulse-demand"
                title={pulseLoadTitle(loadNow?.usualFrom)}
              >
                <span className="pulse-demand-swatch" aria-hidden="true" />
                {loadText}
                {usualText && <small> · {usualText}</small>}
              </p>
            )}
          </div>
          {/* Each dial has its own plot (1.63, JMe Oct 22): the ¢/h dial and its $/h line, then the
              tokens dial and its tokens line. Wide, the dial sits left of its plot; on a phone the
              two dials share a row and the plots follow in the same order (globals.css). Both
              plots read the same 60 minutes. Andrew, Oct 6 round 3 had one overlaid graph under
              both dials. */}
          <HeroPaceGraph
            traffic={trafficMeter}
            pace={paceLine}
            format={paceTick}
            caption={paceUnit === 'cents' ? '¢ per hour' : '$ per hour'}
          />
          {/* The second dial, on every screen (Andrew, Oct 6 round 2: the phone left half the
              card empty): the tokens-per-hour gauge. */}
          <div className="pulse-side">
            <HeroTrafficMeter meter={trafficMeter} />
          </div>
          <HeroTokensGraph traffic={trafficMeter} />
          <div className="pulse-instrument-details">
            {/* Andrew (Oct 6): no reading row above the gauge; the gauge is the $/h, the pill
                the model. The one small line keeps the serving state; Today is the glance's
                tile above the Pulse (1.62 polish). */}
            <p className="small muted pulse-reading-note">
              {settingUp ? 'Not serving yet' : state}
            </p>
            {/* Not tied to `working`: that is off whenever the pace is above 0, and a request can be
                stuck with pay from earlier in the half hour. It shows itself only at 12 min. */}
            {active && <StuckRequest serving={serving} />}
            <div
              className="pulse-session-total"
              role="button"
              tabIndex={0}
              aria-label="Recent earnings. Double-tap or double-click this total, or press Enter, to show or hide credits."
              aria-expanded={creditsOpen}
              aria-controls={`${detailsId}-feed`}
              title="Double-click or double-tap to see recent earnings"
              onDoubleClick={() => setCreditsOpen((open) => !open)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  setCreditsOpen((open) => !open);
                }
              }}
            >
              <span className="small muted">Session</span>
              <strong
                key={`${pulse?.sessionId}:${pulse?.sessionMicroUsd}`}
                className={
                  !paused && viewActive && active && visible
                    ? 'pulse-money-tick'
                    : ''
                }
              >
                {/* The one money format, not 6 decimals (QA, Oct 30: "$0.617800"). */}
                {money(
                  pulse?.sessionMicroUsd == null
                    ? null
                    : pulse.sessionMicroUsd / 1e6,
                )}
              </strong>
            </div>
          </div>
        </div>
        {/* 1.62.1: the Dollars per hour bars are back beside the gauges (JMe, Oct 21: "lost the
            earnings plot"); Earnings detail keeps its chart too. End of day sits beside the total. */}
        <PulseHourlyBars
          monitor={monitor}
          forecast={forecast}
          at={at ?? pulse?.at ?? Date.now() / 1000}
          paused={paused}
          active={viewActive && visible}
          connected={connected}
          extra={extra}
          today={
            <PulseDayOutlook
              active={viewActive && visible}
              paused={paused}
              connected={outlookConnected}
              projection={forecast?.modelProjection}
            />
          }
        />
      </div>
      <div
        className="pulse-feed-details"
        id={`${detailsId}-feed`}
        hidden={!creditsOpen}
      >
        <div className="pulse-feed-title">
          <Sparkles size={15} />
          <span>Recent confirmed</span>
          <span className="muted">fractions of a cent</span>
        </div>
        <div className="chart-toolbar pulse-credit-options">
          <Choice
            label="Recent credit order"
            value={creditSort}
            onChange={setCreditSort}
            options={creditSortOptions.filter((o) => o.value !== 'tokens-desc')}
          />
          <Choice
            label="Recent credits shown"
            value={creditLimit}
            onChange={setCreditLimit}
            options={['5', '10', '20'].map((value) => ({
              value,
              label: `Show ${value}`,
            }))}
          />
        </div>
        <div className="pulse-credit-feed">
          {recent.map((credit) => (
            <div key={credit.id} className="pulse-feed-row">
              <i style={{ background: modelColor(credit.model) }} />
              <span>{shortModel(credit.model)}</span>
              <strong style={{ color: modelColor(credit.model) }}>
                {credit.microUsd >= 0 ? '+' : ''}
                {money(credit.microUsd / 1e6)}
              </strong>
            </div>
          ))}
          {!recent.length && (
            <p className="small muted">{active ? 'None yet' : 'Waiting'}</p>
          )}
        </div>
        <p className="footnote">
          This Mac · {pulse?.events.length ?? 0} recent matched credits.{' '}
          <button
            type="button"
            className="text-link"
            onClick={() => navigation.navigate('charts#credits')}
          >
            Explore saved credit history →
          </button>
        </p>
      </div>
      <div className="pulse-disclosures">
        <button
          type="button"
          className="pulse-details-toggle"
          aria-expanded={creditsOpen}
          aria-controls={`${detailsId}-feed`}
          onClick={() => setCreditsOpen((open) => !open)}
        >
          {creditsOpen ? 'Hide credits' : 'Recent credits'}
          <ChevronDown size={16} />
        </button>
        <button
          type="button"
          className="pulse-details-toggle"
          aria-expanded={detailsOpen}
          aria-controls={`${detailsId}-settings`}
          onClick={() => setDetailsOpen(!detailsOpen)}
        >
          {detailsOpen ? 'Hide settings' : 'Pulse settings'}
          <ChevronDown size={16} />
        </button>
      </div>
      <div
        className="pulse-settings-details"
        id={`${detailsId}-settings`}
        hidden={!detailsOpen}
      >
        {/* 1.62 polish: the window is the 1 min · 5 min · 30 min · 1 h choice under the
            number, and tapping the number switches ¢ and $, so only the comparison is here. */}
        <div className="chart-toolbar pulse-controls">
          <Choice
            label="Compare ¢/h with"
            value={comparisonMode}
            onChange={setComparisonMode}
            options={[
              { value: 'history', label: 'Normal at this hour · all models' },
              { value: 'reference', label: 'Custom reference' },
            ]}
          />
          {comparisonMode === 'reference' && (
            <label className="pulse-reference-input">
              <Input
                type="number"
                min="0.01"
                step="0.01"
                value={referenceUsd}
                placeholder="$/hour"
                onChange={(event) => setReferenceUsd(event.target.value)}
                aria-label="Reference dollars per hour"
              />
              <span>$/hour reference</span>
            </label>
          )}
        </div>
        <p className="footnote pulse-method">
          <Activity size={14} />
          <span>
            {comparisonMode === 'reference'
              ? reference == null
                ? 'Enter a reference for the line under the meter.'
                : `The line under the meter uses your reference: ${money(reference)}/hour.`
              : ''}{' '}
            Darkbloom pays a request when it finishes, so short windows jump; 30
            min is the steady ¢/h. Cold time, warm-ups and base rewards are left
            out of Now ¢/h but still count as earned. Updated{' '}
            {age(pulse?.updatedAt, pulse?.at ?? Date.now() / 1000)}.
            {forecast && (
              <span className="pulse-mobile-copy">
                {' '}
                This hour: {forecast.earnings.detail}
              </span>
            )}
          </span>
        </p>
      </div>
    </section>
  );
}
