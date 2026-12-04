// Analysis › Network › Network volume (Andrew, Oct 26): the whole network's requests, prompt and
// output tokens and list-price pay per Mac, each as an index of its usual level (100), so a slow
// drift shows at a glance. Built by native/network_volume.py from the series this Mac saves.

/** The period picker's choices (RangePicker presets): 1, 3, 7 and 30 days, all history, custom. */
export const VOLUME_PRESETS = ['24h', '3d', '7d', '30d', 'all', 'custom'];

export const VOLUME_LINES = [
  {
    key: 'completion',
    label: 'Output tokens',
    color: 'var(--c-91bcff)',
    strong: true,
  },
  {
    key: 'pay',
    label: 'Pay per Mac',
    color: 'var(--c-82efb5)',
    strong: true,
  },
  {
    key: 'prompt',
    label: 'Prompt tokens',
    color: 'var(--c-8291a6)',
    strong: false,
  },
  {
    key: 'requests',
    label: 'Requests',
    color: 'var(--c-c3cfde)',
    strong: false,
  },
] as const;
export type VolumeLine = (typeof VOLUME_LINES)[number]['key'];
const KEYS = VOLUME_LINES.map((l) => l.key);

export type VolumeBucket = {
  from: number;
  to: number;
  open: boolean;
  values: Record<VolumeLine, number | null>;
  index: Record<VolumeLine, number | null>;
};
export type NetworkVolume = {
  live: boolean;
  bucketSeconds: number;
  span: number;
  buckets: VolumeBucket[];
  usual: Record<VolumeLine, { value: number | null; from: 'before' | 'shown' }>;
  usualPeriod: { before: [number, number]; shown: [number, number] };
  markers: VolumeMarker[];
  coverageStart: number | null;
  at: number;
};
export type VolumeMarker = {
  at: number;
  kind: 'event' | 'dip' | 'burst';
  label: string;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const orNull = (v: unknown) => (finite(v) ? v : null);
const isObject = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

/** The route's answer, or an error for anything else (a version mismatch or a bug). */
export function readNetworkVolume(body: unknown): NetworkVolume {
  if (
    !isObject(body) ||
    !finite(body.bucketSeconds) ||
    !finite(body.span) ||
    !Array.isArray(body.buckets) ||
    !isObject(body.usual) ||
    !isObject(body.usualPeriod) ||
    !finite(body.at)
  )
    throw Error('Network volume is unavailable.');
  const lines = <T>(v: unknown, f: (x: unknown) => T) =>
    Object.fromEntries(
      KEYS.map((k) => [k, f(isObject(v) ? v[k] : null)]),
    ) as Record<VolumeLine, T>;
  const pair = (v: unknown): [number, number] =>
    Array.isArray(v) && finite(v[0]) && finite(v[1]) ? [v[0], v[1]] : [0, 0];
  return {
    live: body.live === true,
    bucketSeconds: body.bucketSeconds,
    span: body.span,
    buckets: body.buckets
      .filter(
        (b): b is Record<string, unknown> =>
          isObject(b) && finite(b.from) && finite(b.to),
      )
      .map((b) => ({
        from: b.from as number,
        to: b.to as number,
        open: b.open === true,
        values: lines(b.values, orNull),
        index: lines(b.index, orNull),
      })),
    usual: lines(body.usual, (u) => ({
      value: isObject(u) ? orNull(u.value) : null,
      from: isObject(u) && u.from === 'before' ? 'before' : 'shown',
    })),
    usualPeriod: {
      before: pair(body.usualPeriod.before),
      shown: pair(body.usualPeriod.shown),
    },
    markers: (Array.isArray(body.markers) ? body.markers : [])
      .filter(
        (m): m is VolumeMarker =>
          isObject(m) &&
          finite(m.at) &&
          (m.kind === 'event' || m.kind === 'dip' || m.kind === 'burst') &&
          typeof m.label === 'string',
      )
      .map((m) => ({ at: m.at, kind: m.kind, label: m.label })),
    coverageStart: orNull(body.coverageStart),
    at: body.at,
  };
}

/** Each line's latest index: the last bucket that has one (the open bucket counts once it has
 * readings, so the label moves every few minutes). */
export function latestIndex(data: NetworkVolume) {
  return Object.fromEntries(
    KEYS.map((k) => {
      for (let i = data.buckets.length - 1; i >= 0; i--) {
        const v = data.buckets[i].index[k];
        if (v !== null) return [k, { value: v, at: data.buckets[i].from }];
      }
      return [k, null];
    }),
  ) as Record<VolumeLine, { value: number; at: number } | null>;
}

/** A period's plain length: "day", "3 days", "week", "30 days". */
export function periodText(seconds: number) {
  const days = Math.round(seconds / 86400);
  if (days <= 1)
    return seconds >= 20 * 3600 ? 'day' : `${Math.round(seconds / 3600)} hours`;
  return days === 7 ? 'week' : `${days} days`;
}

/** The usual level's plain name: "the week before", or "the 3 days shown on average" when this
 * Mac did not save enough of the period before. */
export function usualText(span: number, from: 'before' | 'shown') {
  const period = periodText(span);
  return from === 'before'
    ? `the ${period} before`
    : `the ${period} shown on average`;
}

const spanText = (seconds: number) =>
  seconds >= 2 * 86400
    ? `${Math.round(seconds / 86400)} days`
    : `${Math.round(seconds / 3600)} hours`;

/** The answer above the chart, from the closed buckets in the last quarter of the period:
 * "Over the last 42 hours, pay per Mac is at 96%, output tokens at 53% and requests at 92% of
 * the week before." Pay leads (and sets the tone) when it has the same usual period as the
 * others. Null without output tokens. */
export function volumeHeadline(data: NetworkVolume) {
  const closed = data.buckets.filter((b) => !b.open);
  const tail = closed.slice(-Math.max(1, Math.round(closed.length / 4)));
  if (!tail.length) return null;
  const recent = (k: VolumeLine) => {
    const got = tail.map((b) => b.index[k]).filter(finite);
    return got.length >= tail.length / 2
      ? got.reduce((a, b) => a + b, 0) / got.length
      : null;
  };
  const out = recent('completion'),
    req = recent('requests'),
    // pay only against the same usual period as the others
    pay =
      data.usual.pay.from === data.usual.completion.from ? recent('pay') : null;
  if (out === null) return null;
  const pct = (v: number) => `${Math.round(v)}%`;
  const usual = usualText(data.span, data.usual.completion.from);
  const lead = pay ?? out;
  const tone = lead < 80 ? 'down' : lead > 120 ? 'up' : 'flat';
  const parts = [
    ...(pay !== null ? [`pay per Mac is at ${pct(pay)}`] : []),
    `output tokens ${pay !== null ? '' : 'are '}at ${pct(out)}`,
    ...(req !== null ? [`requests at ${pct(req)}`] : []),
  ];
  const list =
    parts.length > 1
      ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
      : parts[0];
  return {
    tone,
    text: `Over the last ${spanText(tail.length * data.bucketSeconds)}, ${list} of ${usual}.`,
  };
}

/** A line's actual figure for the tooltip: per hour, or cents per Mac-hour for pay. */
export function actualText(key: VolumeLine, v: number | null) {
  if (v === null) return 'no reading';
  if (key === 'pay') return `${(v * 100).toFixed(2)}¢ per Mac-hour`;
  const n = new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumFractionDigits: 1,
  })
    .format(v)
    .replace('K', 'k');
  return `${n} an hour`;
}
