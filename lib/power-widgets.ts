// Readings for the Power and GPU cards on Earnings → Overview, and the power history chart.
// Pure mapping from what the app already collects: the snapshot's hardware block (the telemetry
// helper's one-second systemWatts, gpuPercent and per-process GPU) and /api/energy's minute
// history (native/energy.py). Nothing new is measured, stored or sent.

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

export type PowerHardware = {
  at?: number | null;
  systemWatts?: number | null;
  powerSource?: string | null;
  gpuPercent?: number | null;
  processes?: { pid: number; name: string; gpu?: number | null }[];
};
export type EnergyLatest = {
  at: number;
  watts: number;
  powerSource: string;
} | null;
export type PowerSample = { at: number; watts?: number | null };

/** A reading older than this is not live (the collector's own limit for hardware is 12 s). */
export const LIVE_SECONDS = 12;
/** energy.py ignores readings outside (0, 1000] W; so do the cards. */
const plausibleWatts = (w: unknown): w is number =>
  finite(w) && w > 0 && w <= 1000;

export type PowerReading = {
  watts: number | null;
  /** 'AC Power', 'Battery Power', 'UPS Power' or null. */
  source: string | null;
  live: boolean;
};

/**
 * Watts now: the snapshot's reading while the page is connected and it is fresh, else the
 * energy log's latest reading if it is fresh, else nothing (never an old value shown as live).
 */
export function livePower({
  hardware,
  snapshotAt,
  connected,
  latest,
  now,
}: {
  hardware: PowerHardware | null | undefined;
  snapshotAt: number | null | undefined;
  connected: boolean;
  latest?: EnergyLatest;
  now: number;
}): PowerReading {
  if (
    connected &&
    hardware &&
    plausibleWatts(hardware.systemWatts) &&
    finite(hardware.at) &&
    finite(snapshotAt) &&
    snapshotAt - hardware.at <= LIVE_SECONDS
  )
    return {
      watts: hardware.systemWatts,
      source: hardware.powerSource ?? null,
      live: true,
    };
  if (
    latest &&
    plausibleWatts(latest.watts) &&
    finite(latest.at) &&
    now - latest.at <= LIVE_SECONDS
  )
    return { watts: latest.watts, source: latest.powerSource, live: true };
  return { watts: null, source: null, live: false };
}

/** Short words for the power source line. */
export const powerSourceLabel = (source: string | null) =>
  source === 'AC Power'
    ? 'on AC'
    : source === 'Battery Power'
      ? 'on battery'
      : source === 'UPS Power'
        ? 'on UPS'
        : null;

/** Average, low and peak of the plotted values (bucket averages), ignoring gaps. */
export function seriesSummary(values: (number | null | undefined)[]) {
  const known = values.filter(finite);
  if (!known.length) return { average: null, low: null, peak: null };
  return {
    average: known.reduce((a, b) => a + b, 0) / known.length,
    low: Math.min(...known),
    peak: Math.max(...known),
  };
}

/**
 * Average watts over a range from its measured energy (kWh over observed seconds), the same
 * way energy.py computes each bucket. Null when nothing was observed.
 */
export function averageWatts(
  totals: { kwh: number; seconds: number } | null | undefined,
) {
  return totals &&
    finite(totals.kwh) &&
    finite(totals.seconds) &&
    totals.seconds > 0
    ? (totals.kwh * 3600000) / totals.seconds
    : null;
}

/**
 * An SVG path for a sparkline in a `width` × `height` box: one segment per run of readings,
 * so a gap in the record stays a gap. `max` (and `min`, default 0) fix the scale.
 */
export function sparkPath(
  values: (number | null | undefined)[],
  {
    width,
    height,
    min = 0,
    max,
  }: {
    width: number;
    height: number;
    min?: number;
    max: number;
  },
): string {
  if (values.length === 0 || !(max > min)) return '';
  const step = values.length > 1 ? width / (values.length - 1) : 0;
  const y = (v: number) =>
    height - ((Math.min(max, Math.max(min, v)) - min) / (max - min)) * height;
  const round = (n: number) => Math.round(n * 10) / 10;
  let path = '';
  let open = false;
  values.forEach((v, i) => {
    if (!finite(v)) {
      open = false;
      return;
    }
    const x = round(i * step),
      py = round(y(v));
    const next = values[i + 1];
    if (!open && !finite(next)) {
      // A lone reading: a short dash, so it still shows.
      path += `M${round(Math.max(0, x - 1))} ${py}L${round(Math.min(width, x + 1))} ${py}`;
      return;
    }
    path += `${open ? 'L' : 'M'}${x} ${py}`;
    open = true;
  });
  return path;
}

/**
 * At most `points` values for a sparkline: means of equal runs of readings, a run with no
 * readings stays a gap. (The hardware history comes in 6-second buckets: 600 an hour.)
 */
export function downsample(
  values: (number | null | undefined)[],
  points: number,
): (number | null)[] {
  if (values.length <= points) return values.map((v) => (finite(v) ? v : null));
  const out: (number | null)[] = [];
  for (let i = 0; i < points; i++) {
    const run = values
      .slice(
        Math.floor((i * values.length) / points),
        Math.floor(((i + 1) * values.length) / points),
      )
      .filter(finite);
    out.push(run.length ? run.reduce((a, b) => a + b, 0) / run.length : null);
  }
  return out;
}

/** Scale top for a power sparkline: a little headroom over the peak, at least 10 W. */
export const powerScaleMax = (values: (number | null | undefined)[]) =>
  Math.max(10, Math.ceil(((seriesSummary(values).peak ?? 0) * 1.15) / 5) * 5);

/** Darkbloom's process names (`ps` comm basename): `darkbloom`. */
const DARKBLOOM = /^darkbloom/i;

/**
 * Darkbloom's share of GPU time now, in %: its processes' per-process GPU time (the telemetry
 * helper's AppUsage counters). Null when no Darkbloom process has a GPU counter right now.
 * Per-process GPU time can overlap across queues, so it is capped at 100.
 */
export function darkbloomGpu(processes: PowerHardware['processes']) {
  let total = 0,
    known = false;
  for (const p of processes ?? []) {
    if (!p || typeof p.name !== 'string' || !DARKBLOOM.test(p.name)) continue;
    if (!finite(p.gpu)) continue;
    total += Math.max(0, p.gpu);
    known = true;
  }
  return known ? Math.min(100, total) : null;
}

export type GpuReading = {
  /** Whole-GPU utilisation now, 0–100 (null when stale or unavailable). */
  percent: number | null;
  /** Darkbloom's share, 0–100, when its processes report GPU time. */
  darkbloom: number | null;
};
/** GPU now. The collector already nulls gpuPercent when its reading is stale. */
export function liveGpu(
  hardware: PowerHardware | null | undefined,
  connected: boolean,
): GpuReading {
  if (!connected || !hardware || !finite(hardware.gpuPercent))
    return { percent: null, darkbloom: null };
  return {
    percent: Math.min(100, Math.max(0, hardware.gpuPercent)),
    darkbloom: darkbloomGpu(hardware.processes),
  };
}
