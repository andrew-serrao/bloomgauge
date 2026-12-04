// "It's not you": the Darkbloom-wide outage notice on Overview (Mac and phone).
// Reads /api/snapshot `networkHealth` (native/network_health.py view()); anything
// malformed shows no banner rather than a wrong one.

import { durationText } from './duration-text';

export type NetworkOutage = {
  since: number;
  scope: 'network' | 'model' | 'cell';
  key: string | null;
  dropPct: number;
  detail: string;
  /** What it was measured on; 'api' = Darkbloom's servers answered with errors. */
  signal: 'api' | 'warm' | 'live' | 'model' | 'cell' | null;
  /** 1.60: the measured count before, at the lowest and now (null: unknown or not fresh). */
  before: number | null;
  lowest: number | null;
  current: number | null;
  /** This Mac completed requests in the last 5 minutes; null when its counters can't tell. */
  macWorking: boolean | null;
};

/** A problem that recovered in the last 15 minutes (network_health.py _recovered). */
export type NetworkRecovered = {
  since: number;
  end: number;
  scope: 'network' | 'model' | 'cell';
  key: string | null;
};

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const SCOPES = ['network', 'model', 'cell'];
const SIGNALS = ['api', 'warm', 'live', 'model', 'cell'];

export function networkOutage(health: unknown): NetworkOutage | null {
  const o = record(health) ? health.outage : null;
  if (
    !record(o) ||
    !finite(o.since) ||
    o.since <= 0 ||
    !SCOPES.includes(o.scope as string) ||
    !(o.key === null || typeof o.key === 'string') ||
    (o.scope !== 'network' && !o.key) ||
    !finite(o.dropPct) ||
    o.dropPct < 0 ||
    o.dropPct > 100 ||
    typeof o.detail !== 'string'
  )
    return null;
  const signal =
    typeof o.signal === 'string' && SIGNALS.includes(o.signal)
      ? (o.signal as NetworkOutage['signal'])
      : null;
  const count = (v: unknown) => (finite(v) && v >= 0 ? v : null);
  return {
    since: o.since,
    scope: o.scope as NetworkOutage['scope'],
    key: o.key as string | null,
    dropPct: o.dropPct,
    detail: o.detail,
    signal,
    before: count(o.before) || null,
    lowest: count(o.lowest),
    current: count(o.current),
    macWorking: typeof o.macWorking === 'boolean' ? o.macWorking : null,
  };
}

export function networkRecovered(health: unknown): NetworkRecovered | null {
  if (record(health) && health.outage) return null;
  const r = record(health) ? health.recovered : null;
  if (
    !record(r) ||
    !finite(r.since) ||
    !finite(r.end) ||
    r.since <= 0 ||
    r.end < r.since ||
    !SCOPES.includes(r.scope as string) ||
    !(r.key === null || typeof r.key === 'string')
  )
    return null;
  return {
    since: r.since,
    end: r.end,
    scope: r.scope as NetworkRecovered['scope'],
    key: r.key as string | null,
  };
}

/** Share of the Macs missing now (current against before), else the worst (dropPct). */
export function dropNow(outage: NetworkOutage): number {
  const { before, current } = outage;
  if (outage.signal === 'api' || before === null || current === null)
    return outage.dropPct;
  return Math.min(100, Math.max(0, 100 * (1 - current / before)));
}

/** 'yesterday 18:15', 'Mon 18:15' (older, within a week) or just the time today. */
export function sinceLabel(
  since: number,
  now: number,
  time: (seconds: number) => string = clockTime,
): string {
  const day = (s: number) => {
    const d = new Date(s * 1000);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  };
  const days = Math.round((day(now) - day(since)) / 86400000);
  if (days <= 0) return time(since);
  if (days === 1) return `yesterday ${time(since)}`;
  const weekday = new Date(since * 1000).toLocaleDateString([], {
    weekday: 'short',
  });
  return `${weekday} ${time(since)}`;
}

/** 'HH:MM' in the viewer's time zone. */
export const clockTime = (seconds: number) =>
  new Date(seconds * 1000).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  });

/**
 * The banner line (native/network_health.py describe() words the log in longer form):
 * "Darkbloom network problem since HH:MM · X% of Macs not getting work. Not your Mac."
 * X is the share missing now (dropNow); once most are back (RECOVERING) it says so instead.
 * What BloomGauge holds meanwhile (native/network_health.py stall_wait) isn't said here
 * (58 copy cut).
 */
export function outageMessage(
  outage: NetworkOutage,
  time: (seconds: number) => string = clockTime,
  model: (id: string) => string = (id) => id,
  now: number = Date.now() / 1000,
): string {
  const head = `Darkbloom network problem since ${sinceLabel(outage.since, now, time)}`;
  const tail = '. Not your Mac.';
  if (outage.signal === 'api') return `${head} · Darkbloom servers down${tail}`;
  const who =
    outage.scope === 'model' && outage.key
      ? `of Macs serving ${model(outage.key)}`
      : outage.scope === 'cell' && outage.key
        ? `of ${cellLabel(outage.key)} Macs`
        : 'of Macs';
  const missing = dropNow(outage);
  if (100 - missing >= RECOVERING)
    return `${head} · recovering, ${Math.round(100 - missing)}% ${who} back${tail}`;
  return `${head} · ${Math.round(missing)}% ${who} not getting work${tail}`;
}

/** At least this share of the Macs back (native/network_health.py RECOVER): "recovering". */
export const RECOVERING = 85;

/**
 * The second line: the counts (before, lowest, now), how long so far and, when this Mac's own
 * traffic says so, that it is still working. Without counts, native's detail sentence.
 */
export function outageDetail(
  outage: NetworkOutage,
  now: number = Date.now() / 1000,
): string {
  const n = (v: number) => Math.round(v).toLocaleString('en-US');
  const label =
    outage.scope === 'model'
      ? 'Macs warm on this model'
      : outage.scope === 'cell'
        ? 'Online Macs of this type'
        : 'Macs ready to serve';
  const { before, lowest, current } = outage;
  const counts =
    outage.signal !== 'api' && before !== null && lowest !== null
      ? `${label}: ${current !== null ? `${n(current)} now, ` : ''}${n(before)} before, ${n(lowest)} at the lowest`
      : outage.detail.replace(/\.$/, '');
  const parts = [counts, `${duration(now - outage.since)} so far`];
  const mac =
    outage.macWorking === true ? ' Your Mac is still getting work.' : '';
  return `${parts.join(' · ')}.${mac}`;
}

/** 'Darkbloom network problem over · 18:15 to 18:42 (27 min).' */
export function recoveredMessage(
  r: NetworkRecovered,
  time: (seconds: number) => string = clockTime,
  now: number = Date.now() / 1000,
): string {
  const what =
    r.scope === 'network'
      ? 'Darkbloom network problem'
      : r.scope === 'cell' && r.key
        ? `Darkbloom problem for ${cellLabel(r.key)} Macs`
        : 'Darkbloom problem for one model';
  return `${what} over · ${sinceLabel(r.since, now, time)} to ${time(r.end)} (${duration(r.end - r.since)}).`;
}

/** '7 min', '2 h 10 min', '3 h': whole minutes, never rounded up (lib/duration-text.ts). */
export function duration(seconds: number): string {
  return durationText(Math.floor(Math.max(0, seconds) / 60));
}

/** 'M5 Pro|48' -> 'M5 Pro 48 GB'; 'M5 Pro|all' -> 'M5 Pro, any memory'. */
export function cellLabel(cell: string): string {
  const [name, memory] = [
    cell.slice(0, cell.lastIndexOf('|')),
    cell.slice(cell.lastIndexOf('|') + 1),
  ];
  if (name && memory === 'all') return `${name}, any memory`;
  return name && /^\d+$/.test(memory) ? `${name} ${memory} GB` : cell;
}
