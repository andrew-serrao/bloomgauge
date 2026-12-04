export type PulseCredit = {
  id: number;
  at: number;
  receivedAt: number;
  microUsd: number;
  model: string;
};
export type EarningsPulseData = {
  reporting?: import('./pulse-run-status').MultiModelReporting;
  at: number;
  streamId: string | null;
  sessionId: number | null;
  status: string;
  detail?: string;
  models: string[];
  updatedAt: number | null;
  pollSeconds: number;
  cacheSeconds: number;
  windows: Record<
    string,
    {
      ratePerHour: number | null;
      microUsd: number;
      /** Paid jobs in the window and the newest one's time (1.63; absent from an older
       * collector, whose `events` hold only the last two minutes). */
      jobs?: number;
      /** Of those jobs, the ones that paid $0.000002 or less and what they paid (native/tiny_jobs.py;
       * absent from an older collector). */
      tiny?: number;
      tinyMicroUsd?: number;
      lastAt?: number | null;
      seconds: number;
      end: number;
    }
  >;
  baseline: {
    ratePerHour: number | null;
    hours: number;
    models: string[];
    scope?: 'weekday_hour' | 'daytype_hour' | 'hour' | 'model' | 'learning';
    days?: number;
    totalHours?: number;
    totalDays?: number;
    localHour?: number;
    localWeekday?: number;
    timezone?: string;
    detail?: string;
  } | null;
  sessionMicroUsd: number | null;
  events: PulseCredit[];
  demand?: PulseDemand | null;
  peers?: PulseBenchmark | null;
  /** The money ruler (beta 57, native/collector.py pulse_ruler; read by lib/pulse-ruler.ts):
   * this Mac's own last 7 days, every model, for the meter and the hour graph. Absent from an
   * older collector. */
  ruler?: import('./pulse-ruler').PulseRulerData | null;
};
export type PulseCursor = { key: string; at: number; ids: number[] };

// Opening/resuming/reconnecting seeds the watermark. A backlog is never played
// as though the Mac just earned it. Scope changes also discard queued motion.
export function creditArrivals(
  previous: PulseCursor | null,
  pulse: EarningsPulseData,
  active: boolean,
) {
  const key = `${pulse.streamId ?? ''}:${pulse.sessionId ?? ''}`;
  const ids = pulse.events.map((event) => event.id);
  const seed =
    !active ||
    !previous ||
    previous.key !== key ||
    pulse.at - previous.at > 10 ||
    pulse.at < previous.at;
  const known = new Set(previous?.ids ?? []);
  const events = seed
    ? []
    : pulse.events.filter(
        (event) =>
          !known.has(event.id) &&
          event.microUsd > 0 &&
          Number.isSafeInteger(event.microUsd) &&
          event.receivedAt >= pulse.at - 45 &&
          event.receivedAt <= pulse.at + 2,
      );
  return {
    reset: seed,
    cursor: active
      ? {
          key,
          at: pulse.at,
          ids: [
            ...new Set([
              ...ids,
              ...(previous?.key === key ? previous.ids : []),
            ]),
          ].slice(0, 256),
        }
      : null,
    events,
  };
}

/** The pace windows the collector computes (native/live_earnings.py PACE_WINDOWS). Darkbloom
 * pays a request when it finishes, so a few long requests finishing together make a short
 * window jump: JMe's 4-model Mac read 3.2× its usual pace on 5 minutes while its hour came in
 * near normal (Oct 3). The steady 30 minutes is the default; the choice is kept per device. */
export const pulseWindowOptions = [
  { value: '1800', label: 'Last 30 minutes · steady' },
  { value: '3600', label: 'Last hour · like the hourly bars' },
  { value: '300', label: 'Last 5 minutes · jumps when requests finish' },
  { value: '60', label: 'Last 60 seconds · instant' },
] as const;
export type PulseWindow = (typeof pulseWindowOptions)[number]['value'];
export const STEADY_PULSE_WINDOW: PulseWindow = '1800';
export const pulseWindowKey = 'bloom.pulse.window.v1';
export function readPulseWindow(value: unknown): PulseWindow {
  return (
    pulseWindowOptions.find((option) => option.value === value)?.value ??
    STEADY_PULSE_WINDOW
  );
}
/** The same choice, saved for this device (the meter's control and Pulse settings share it). */
export function savePulseWindow(
  value: unknown,
  storage: Pick<Storage, 'setItem'> | null | undefined,
): PulseWindow {
  const next = readPulseWindow(value);
  try {
    storage?.setItem(pulseWindowKey, next);
  } catch {}
  return next;
}

/** The meter's own window control (Andrew, Oct 7: "make the pulse timeframe change option
 * more obvious"): the same four windows, shortest first, in short words. It is the small
 * "30 min avg" label under the meter, too. Not "Now ¢/h": that name is the 30 minutes only. */
export const PULSE_WINDOW_CONTROL_LABEL = 'Average ¢/h over';
export const pulseWindowChips: readonly { value: PulseWindow; label: string }[] =
  [
    { value: '60', label: '1 min' },
    { value: '300', label: '5 min' },
    { value: '1800', label: '30 min' },
    { value: '3600', label: '1 h' },
  ];
export function pulseWindowChipLabel(value: unknown) {
  const window = readPulseWindow(value);
  return pulseWindowChips.find((chip) => chip.value === window)!.label;
}

/** Now ¢/h is the 30-minute average everywhere (glossary; the menu bar, My Macs, the Idle
 * test). On another window the Pulse's number carries that window ("per hour · 5 min", the
 * chip's words) and is never called Now: '' for the steady 30 minutes. */
export function pulseWindowTag(windowSeconds: unknown): string {
  const window = readPulseWindow(windowSeconds);
  return window === STEADY_PULSE_WINDOW ? '' : pulseWindowChipLabel(window);
}

/** The Pulse's number in words (screen readers): "Now 20.53¢ per hour", or on another window
 * "20.53¢ per hour, 5 min average". */
export function pulseRateText(windowSeconds: unknown, pace: string): string {
  const tag = pulseWindowTag(windowSeconds);
  return tag ? `${pace} per hour, ${tag} average` : `Now ${pace} per hour`;
}

/** The meter's ⓘ: which window the number averages, that Now ¢/h is always the 30 minutes (as
 * in the menu bar and My Macs), and why the hour graph's line (the 60 s reading, lib/hero-pace
 * HERO_PACE_WINDOW) moves first. */
export function pulseWindowAbout(windowSeconds: unknown) {
  const window = readPulseWindow(windowSeconds);
  const tag = pulseWindowTag(window);
  const span =
    window === '60'
      ? 'the last minute'
      : window === '300'
        ? 'the last 5 minutes'
        : window === '3600'
          ? 'the last hour'
          : 'the last 30 minutes';
  const graph =
    window === '60'
      ? 'The per hour line on the hour graph is the same 60-second reading.'
      : `The per hour line on the hour graph is a 60-second reading, so it moves first and ${tag ? 'this number' : 'Now ¢/h'} catches up.`;
  return tag
    ? `This number is the average over ${span} (“per hour · ${tag}”). Now ¢/h is always the last 30 minutes, as in the menu bar and All Macs: pick 30 min under the number to see it. ${graph}`
    : `Now ¢/h is the average over ${span}, as in the menu bar and All Macs. Pick 1 min, 5 min or 1 h under the number to see another window; the number then says which (“per hour · 5 min”). ${graph}`;
}
/** Before the 30-minute or hour window holds this much warm time, one request finishing
 * early in a session would still decide the rating, so the meter waits. */
export const PULSE_SETTLE_SECONDS = 600;
export function pulseSettled(
  windowSeconds: string,
  seconds: number | null | undefined,
) {
  return (
    Number(windowSeconds) < 1800 ||
    (seconds != null && seconds >= PULSE_SETTLE_SECONDS)
  );
}

/** The window line under the meter: "30-minute window · 12 warm minutes so far". */
export function pulseWindowText(
  windowSeconds: string,
  window: { seconds: number } | null | undefined,
) {
  const long = Number(windowSeconds) >= 1800;
  const name =
    windowSeconds === '60'
      ? ['60-second', '60s']
      : windowSeconds === '300'
        ? ['5-minute', '5m']
        : windowSeconds === '3600'
          ? ['1-hour', '1h']
          : ['30-minute', '30m'];
  const seconds = window?.seconds ?? 0;
  const partial = !!window && seconds > 0 && seconds < Number(windowSeconds);
  const covered = long
    ? `${Math.floor(seconds / 60)} warm minute${Math.floor(seconds / 60) === 1 ? '' : 's'}`
    : `${Math.round(seconds)} warm seconds`;
  return {
    desktop: `${name[0]} confirmed window${partial ? ` · ${covered} so far` : ''}`,
    mobile: `${name[1]} window${partial ? ` · ${long ? `${Math.floor(seconds / 60)}m` : `${Math.round(seconds)}s`} warm` : ''}`,
  };
}

export function pulseComparison(
  rate: number | null | undefined,
  reference: number,
) {
  if (
    rate == null ||
    !Number.isFinite(rate) ||
    !Number.isFinite(reference) ||
    reference <= 0
  )
    return null;
  return {
    ratio: rate / reference,
    gauge: Math.min(2, Math.max(0, rate / reference)),
    percent: (rate / reference - 1) * 100,
  };
}

/** A model reference for Now ¢/h: this model set's own history (native/live_earnings.py; only
 * it can suggest work isn't reaching this Mac, pulseDemandView's hint) or a typed $/h (the line
 * under the meter then reads "1.3× your reference"). Since beta 57 neither is the meter's
 * scale: that is this Mac's money ruler (lib/pulse-ruler.ts). */
export function pulseReference(
  mode: string,
  historical: number | null | undefined,
  custom: string,
) {
  const typed = custom.trim() === '' ? NaN : Number(custom);
  if (mode === 'reference')
    return Number.isFinite(typed) && typed > 0
      ? { value: typed, source: 'custom' as const, routing: false }
      : { value: null, source: null, routing: false };
  return historical != null && Number.isFinite(historical) && historical > 0
    ? { value: historical, source: 'history' as const, routing: true }
    : { value: null, source: null, routing: false };
}

export function creditBursts(events: PulseCredit[]) {
  const individual = events
    .slice(0, 10)
    .map((event) => ({ ...event, count: 1 }));
  const rest = events.slice(10);
  if (rest.length)
    individual.push({
      ...rest[0],
      microUsd: rest.reduce((sum, event) => sum + event.microUsd, 0),
      count: rest.length,
      model: 'Credit batch',
    });
  return individual;
}

// Traffic intensity only (More → Activity's tokens dial, components/dashboard/traffic-pulse.tsx):
// a × of its own reference on a scale that doubles past 80%. Colors only; the Earnings pulse has
// no × scale or band words of its own since beta 57 (lib/pulse-ruler.ts: one money ruler).
export function pulseDial(ratio: number | null | undefined, previousScale = 4) {
  const valid = ratio != null && Number.isFinite(ratio);
  const value = valid ? Math.max(0, ratio) : 0;
  // Expand before the needle reaches the stop, but only contract once the
  // previous range is mostly empty. Small pace changes must not halve/double
  // the visual scale on every reading near a boundary.
  let scale =
    Number.isFinite(previousScale) && previousScale >= 4 ? previousScale : 4;
  if (valid) {
    while (value > scale * 0.8 && scale < Number.MAX_VALUE / 2) scale *= 2;
    while (scale > 4 && value < scale * 0.3) scale /= 2;
  }
  return { scale, fraction: Math.min(1, value / scale), color: ratioColor(ratio) };
}

function ratioColor(ratio: number | null | undefined) {
  const valid = ratio != null && Number.isFinite(ratio);
  const value = valid ? Math.max(0, ratio) : 0;
  return !valid
    ? 'var(--c-91a497)'
    : value < 1
      ? 'var(--c-87b9ff)'
      : value < 2
        ? 'var(--c-82efb5)'
        : value < 3
          ? 'var(--c-ffd079)'
          : value < 5
            ? 'var(--c-ff9b64)'
            : 'var(--c-f68cce)';
}

/** The Pulse meter's outer Load arc: load ÷ usual from 0 to this (glossary ×usual). */
export const PULSE_LOAD_TOP = 4;

/** The Load line's hover text. `from`: whose readings the usual stands on (lib/model-load.ts):
 * the network's hourly counters until this Mac has a week of its own. The number is the same
 * kind either way (this model's Load at this hour, last 7 days), so only the hover names it. */
export const pulseLoadTitle = (from?: 'own' | 'network' | null) =>
  `Requests per warm Mac for this model now (the last few minutes), as on Model demand, against its usual at this hour over the last 7 days${
    from === 'network'
      ? ', from the network’s hourly counters until this Mac has a week of its own readings'
      : ''
  }. Outer arc: 0 to ${PULSE_LOAD_TOP}× usual.`;

/** Network demand for the serving model (native/pulse_demand.py): one live capacity reading
 * against a 30-day usual. Still in the snapshot, no longer shown: the Pulse's Load line reads the
 * Model demand card's Load instead (PulseLoad), so Overview has one Load number (glossary). */
export type PulseDemand = {
  model: string;
  at: number;
  load: number;
  warm: number;
  pressure: number;
  typicalPressure: number | null;
  typicalSamples: number;
  ratio: number | null;
};
/** The Model demand card's Load for the serving model (components/dashboard/demand-history.ts
 * modelLoadNow): requests per warm Mac now (lib/model-load.ts NOW_SECONDS), and the usual at
 * this hour. */
export type PulseLoad = { at: number; load: number; usual: number | null };
const ok = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0;

/** The Load line and outer arc on the Pulse meter, the arc 0 to `scale` × usual
 * (PULSE_LOAD_TOP); null hides it. `ratio` is load ÷ usual (glossary "×usual"). `paceRatio`:
 * Now ¢/h ÷ this model set's own history, for the routing hint. */
export function pulseDemandView(
  value: PulseLoad | null | undefined,
  scale: number,
  paceRatio: number | null | undefined,
  now: number,
) {
  if (!value || typeof value !== 'object') return null;
  if (!ok(value.at) || !ok(value.load) || !(value.usual === null || ok(value.usual)))
    return null;
  // The reading is the newest few minutes; a history that stopped updating is not "now".
  if (now - value.at > 900) return null;
  const { load, usual } = value;
  const ratio = usual != null && usual > 0 ? load / usual : null;
  const pace =
    paceRatio != null && Number.isFinite(paceRatio) ? paceRatio : null;
  // Low pay with usual-or-higher load points at routing; both low means the network is quiet.
  // The component words it with the ratio as a number (glossary: never busy/quiet).
  const hint: 'routing' | 'low' | null =
    ratio == null || pace == null
      ? null
      : ratio >= 0.8 && pace < 0.5
        ? 'routing'
        : ratio < 0.5 && pace < 0.5
          ? 'low'
          : null;
  return {
    load,
    ratio,
    fraction: ratio == null ? null : Math.min(1, ratio / scale),
    hint,
  };
}

/** "Macs like yours" (native/network_evidence.py `benchmark`): this Mac's requests per hour
 * on its model against the median of same-cell, same-model, same-level (dedicated or mixed)
 * Macs in Darkbloom's public counters, over the last `hours`. */
export type PulseBenchmark = {
  at: number;
  hours: number;
  cell: string;
  model: string;
  dedicated: boolean;
  windows: number;
  peers: number;
  percentile: number | null;
  reqPerHour: number;
  peerMedianReqPerHour: number;
  peerZeroShare: number | null;
  usdPerRequest: number | null;
  usdBasis: 'own' | 'list' | null;
  usdPerHour: number | null;
  peerUsdPerHour: number | null;
};
/** Below this many peers a median says little (network_evidence.MIN_PROVIDERS). */
export const PEER_BENCHMARK_MIN = 5;
/** Windows close every ~5 minutes; three missed ones make the comparison stale. */
export const PEER_BENCHMARK_FRESH_SECONDS = 900;

const ordinal = (n: number) => {
  const tens = n % 100;
  const suffix =
    tens >= 11 && tens <= 13
      ? 'th'
      : (['th', 'st', 'nd', 'rd'][n % 10] ?? 'th');
  return `${n}${suffix}`;
};
const perHour = (n: number) =>
  n >= 100 ? String(Math.round(n)) : n >= 10 ? n.toFixed(0) : n.toFixed(1);

/** The Pulse's benchmark line, or null to hide it: too few peers, stale windows, a model
 * that isn't serving now, or a malformed payload. */
export function pulseBenchmarkView(
  value: unknown,
  now: number,
  serving: string[] = [],
) {
  if (!value || typeof value !== 'object') return null;
  const b = value as Record<string, unknown>;
  if (
    typeof b.model !== 'string' ||
    typeof b.cell !== 'string' ||
    typeof b.dedicated !== 'boolean' ||
    !ok(b.at) ||
    !ok(b.hours) ||
    !ok(b.peers) ||
    !ok(b.reqPerHour) ||
    !ok(b.peerMedianReqPerHour) ||
    !(b.percentile === null || (ok(b.percentile) && b.percentile <= 1)) ||
    !(b.usdPerHour == null || ok(b.usdPerHour)) ||
    !(b.peerUsdPerHour == null || ok(b.peerUsdPerHour))
  )
    return null;
  if ((b.peers as number) < PEER_BENCHMARK_MIN) return null;
  if (now - (b.at as number) > PEER_BENCHMARK_FRESH_SECONDS) return null;
  if (serving.length && !serving.includes(b.model)) return null;
  const pct =
    b.percentile == null
      ? null
      : Math.min(99, Math.max(1, Math.round((b.percentile as number) * 100)));
  const own = b.reqPerHour as number,
    median = b.peerMedianReqPerHour as number,
    peers = Math.round(b.peers as number);
  const level = b.dedicated ? 'dedicated' : 'mixed';
  return {
    percentile: pct == null ? null : `${ordinal(pct)} percentile`,
    // Well above / below the median: 25% either way.
    tone:
      median > 0 && own >= median * 1.25
        ? ('above' as const)
        : own <= median * 0.75
          ? ('below' as const)
          : ('typical' as const),
    requests: `${perHour(own)} req/h vs ${perHour(median)} median`,
    peers: `${peers} Mac${peers === 1 ? '' : 's'}`,
    usdPerHour: (b.usdPerHour as number | null) ?? null,
    peerUsdPerHour: (b.peerUsdPerHour as number | null) ?? null,
    title:
      `This Mac against ${peers} other ${b.cell.replace('|', ' ')} GB Macs serving the same model (${level}) in Darkbloom’s public counters, over the last ${b.hours} h. ` +
      (b.usdBasis === 'own'
        ? 'Dollars use this Mac’s own recent pay per request.'
        : 'Dollars are estimates: list price × the network’s tokens per request.'),
  };
}

/** The Pulse meter's pace can read in cents (20.53¢) or dollars ($0.21) per hour;
 * cents are the default. The choice is kept per device. */
export type PaceUnit = 'cents' | 'dollars';
export const paceUnitKey = 'bloom.pulse.pace-unit.v1';
export function readPaceUnit(value: unknown): PaceUnit {
  return value === 'dollars' ? 'dollars' : 'cents';
}
const centsPerHour = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
/** Cents with two decimals, so small paces (1.20¢) never read as zero. */
export function paceCents(usdPerHour: number | null | undefined) {
  return usdPerHour == null || !Number.isFinite(usdPerHour)
    ? '—'
    : `${centsPerHour.format(usdPerHour * 100)}¢`;
}
