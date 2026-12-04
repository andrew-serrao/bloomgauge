// Help › Activity log › Hours: one row per hour of what this Mac did and earned
// (native/activity_hours.py, GET /api/activity/hours). A bar per hour, the model that carried it,
// requests and pay; one tap opens the hour's models and the Mac's readings. Nothing is sent.
import { modelLabel } from './model-label';
import { usdText } from './activity-log';

export type HourModel = {
  hour: number;
  model: string;
  ready_min: number;
  loaded_min: number;
  serving_min: number;
  requests: number | null;
  prompt_tokens: number | null;
  output_tokens: number | null;
  prompt_p50: number | null;
  prompt_p90: number | null;
  output_p50: number | null;
  output_p90: number | null;
  paid_jobs: number | null;
  /** Millionths of a dollar; null: the earnings feed did not cover the hour. */
  paid_micro: number | null;
  net_active: number | null;
  net_queued: number | null;
  net_warm: number | null;
  net_routable: number | null;
};
export type HourRow = {
  hour: number;
  awake_min: number;
  ready_min: number;
  serving_min: number;
  loading_min: number;
  cpu_avg: number | null;
  gpu_avg: number | null;
  gpu_max: number | null;
  mem_gb_avg: number | null;
  mem_gb_max: number | null;
  cpu_temp_max: number | null;
  gpu_temp_max: number | null;
  power_w_avg: number | null;
  battery_min: number | null;
  ttft_p50_ms: number | null;
  ttft_p90_ms: number | null;
  disk_darkbloom_mb: number | null;
  disk_mac_mb: number | null;
  base_micro: number | null;
  paid_micro: number | null;
  models: HourModel[];
};
export type ActivityHours = { keepDays: number; hours: HourRow[] };

const isRecord = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);
const numOrNull = (n: unknown): n is number | null => n === null || num(n);

const HOUR_REQUIRED = [
  'hour',
  'awake_min',
  'ready_min',
  'serving_min',
  'loading_min',
];
const HOUR_OPTIONAL = [
  'cpu_avg',
  'gpu_avg',
  'gpu_max',
  'mem_gb_avg',
  'mem_gb_max',
  'cpu_temp_max',
  'gpu_temp_max',
  'power_w_avg',
  'battery_min',
  'ttft_p50_ms',
  'ttft_p90_ms',
  'disk_darkbloom_mb',
  'disk_mac_mb',
  'base_micro',
  'paid_micro',
];
const MODEL_REQUIRED = ['hour', 'ready_min', 'loaded_min', 'serving_min'];
const MODEL_OPTIONAL = [
  'requests',
  'prompt_tokens',
  'output_tokens',
  'prompt_p50',
  'prompt_p90',
  'output_p50',
  'output_p90',
  'paid_jobs',
  'paid_micro',
  'net_active',
  'net_queued',
  'net_warm',
  'net_routable',
];

function readModel(v: unknown): HourModel | null {
  if (!isRecord(v) || typeof v.model !== 'string' || !v.model) return null;
  if (!MODEL_REQUIRED.every((k) => num(v[k]) && (v[k] as number) >= 0))
    return null;
  if (!MODEL_OPTIONAL.every((k) => numOrNull(v[k] ?? null))) return null;
  const out: Record<string, unknown> = { model: v.model };
  for (const k of MODEL_REQUIRED) out[k] = v[k];
  for (const k of MODEL_OPTIONAL) out[k] = v[k] ?? null;
  return out as HourModel;
}

/** The answer when it is whole; null otherwise ({available: false} reads as an empty answer). */
export function readActivityHours(value: unknown): ActivityHours | null {
  if (!isRecord(value)) return null;
  if (value.available === false) return { keepDays: 0, hours: [] };
  if (
    value.available !== true ||
    !num(value.keepDays) ||
    !Array.isArray(value.hours)
  )
    return null;
  const hours: HourRow[] = [];
  for (const h of value.hours) {
    if (
      !isRecord(h) ||
      !HOUR_REQUIRED.every((k) => num(h[k]) && (h[k] as number) >= 0)
    )
      return null;
    if (!HOUR_OPTIONAL.every((k) => numOrNull(h[k] ?? null))) return null;
    if (!Array.isArray(h.models)) return null;
    const models: HourModel[] = [];
    for (const m of h.models) {
      const read = readModel(m);
      if (!read) return null;
      models.push(read);
    }
    const row: Record<string, unknown> = { models };
    for (const k of HOUR_REQUIRED) row[k] = h[k];
    for (const k of HOUR_OPTIONAL) row[k] = h[k] ?? null;
    hours.push(row as HourRow);
  }
  return { keepDays: value.keepDays, hours };
}

// -- the view ------------------------------------------------------------------------------------

export type HourBar = {
  /** Minutes of the hour, each 0-60; they add up to at most 60. */
  serving: number;
  idle: number;
  loading: number;
  /** The rest: no model ready. */
  none: number;
};
export type HourLine = {
  hour: number;
  /** false: nothing was recorded for this hour (BloomGauge was not running, or it is too old). */
  known: boolean;
  bar: HourBar;
  /** The model that was ready longest, with "+1" for each other. */
  model: string;
  requests: number | null;
  /** Dollars, or null while the hour's pay is not known. */
  usd: number | null;
  usdText: string;
  /** For a screen reader and the bar's tooltip. */
  summary: string;
  row: HourRow | null;
};

const clamp = (n: number, lo: number, hi: number) =>
  Math.max(lo, Math.min(hi, n));

export function barOf(
  row: Pick<HourRow, 'ready_min' | 'serving_min' | 'loading_min'>,
): HourBar {
  const serving = clamp(Math.round(row.serving_min), 0, 60);
  const idle = clamp(Math.round(row.ready_min) - serving, 0, 60 - serving);
  const loading = clamp(Math.round(row.loading_min), 0, 60 - serving - idle);
  return { serving, idle, loading, none: 60 - serving - idle - loading };
}

const hourClock = new Intl.DateTimeFormat(undefined, { hour: 'numeric' });
/** "10 AM". */
export function hourText(hour: number): string {
  return hourClock.format(new Date(hour * 1000));
}

function modelText(row: HourRow): string {
  const models = [...row.models].sort(
    (a, b) => b.ready_min - a.ready_min || b.loaded_min - a.loaded_min,
  );
  if (!models.length) return '';
  const first = modelLabel(models[0].model);
  return models.length > 1 ? `${first} +${models.length - 1}` : first;
}

/** The last `count` whole hours before `now`, oldest first, a line each; an hour with no row
 * is a line that says nothing was recorded. */
export function hourLines(
  data: ActivityHours | null,
  now: number,
  count = 24,
): HourLine[] {
  const by = new Map((data?.hours ?? []).map((h) => [h.hour, h]));
  const last = Math.floor(now / 3600) * 3600 - 3600;
  const lines: HourLine[] = [];
  for (let i = count - 1; i >= 0; i--) {
    const hour = last - i * 3600;
    const row = by.get(hour) ?? null;
    if (!row) {
      lines.push({
        hour,
        known: false,
        bar: { serving: 0, idle: 0, loading: 0, none: 60 },
        model: '',
        requests: null,
        usd: null,
        usdText: '—',
        summary: `${hourText(hour)}: nothing recorded`,
        row: null,
      });
      continue;
    }
    const requests = row.models.some((m) => m.requests !== null)
      ? Math.round(row.models.reduce((s, m) => s + (m.requests ?? 0), 0))
      : null;
    const usd = row.paid_micro === null ? null : row.paid_micro / 1e6;
    const bar = barOf(row);
    lines.push({
      hour,
      known: true,
      bar,
      model: modelText(row),
      requests,
      usd,
      usdText: usd === null ? '—' : usdText(usd),
      summary:
        `${hourText(hour)}: ${bar.serving} min serving, ${bar.idle} min ready, ` +
        `${bar.loading} min loaded, not ready` +
        (requests === null ? '' : `, ${requests} requests`),
      row,
    });
  }
  return lines;
}

export type HoursTotals = {
  readyMin: number;
  servingMin: number;
  requests: number;
  /** Dollars over the hours whose pay is known. */
  usd: number;
  /** How many of the hours had no pay figure. */
  unpaid: number;
};
export function hoursTotals(lines: readonly HourLine[]): HoursTotals {
  const t: HoursTotals = {
    readyMin: 0,
    servingMin: 0,
    requests: 0,
    usd: 0,
    unpaid: 0,
  };
  for (const l of lines) {
    if (!l.row) continue;
    t.readyMin += l.row.ready_min;
    t.servingMin += l.row.serving_min;
    t.requests += l.requests ?? 0;
    if (l.usd === null) t.unpaid++;
    else t.usd += l.usd;
  }
  return t;
}

/** The label/value pairs of an opened hour's Mac readings; a reading the Mac did not take is
 * left out. */
export function machineFacts(row: HourRow): { label: string; value: string }[] {
  const out: { label: string; value: string }[] = [];
  const add = (label: string, v: number | null, fmt: (n: number) => string) => {
    if (v !== null) out.push({ label, value: fmt(v) });
  };
  const pct = (n: number) => `${Math.round(n)}%`;
  add('CPU, average', row.cpu_avg, pct);
  add('GPU, average', row.gpu_avg, pct);
  add('GPU, peak', row.gpu_max, pct);
  add(
    'Memory in use, peak',
    row.mem_gb_max,
    (n) => `${Math.round(n * 10) / 10} GB`,
  );
  add('CPU temperature, peak', row.cpu_temp_max, (n) => `${Math.round(n)}°C`);
  add('GPU temperature, peak', row.gpu_temp_max, (n) => `${Math.round(n)}°C`);
  add('Power, average', row.power_w_avg, (n) => `${Math.round(n)} W`);
  add('On battery', row.battery_min, (n) => `${n} min`);
  add('First token, typical', row.ttft_p50_ms, (n) => `${Math.round(n)} ms`);
  add('First token, slow end', row.ttft_p90_ms, (n) => `${Math.round(n)} ms`);
  add(
    'Darkbloom wrote to disk',
    row.disk_darkbloom_mb,
    (n) => `${Math.round(n)} MB`,
  );
  add('Base reward', row.base_micro, (n) => usdText(n / 1e6));
  return out;
}
