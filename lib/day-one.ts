// The day-one card (user enablement, Oct 21: a new user asked why BloomGauge "isn't loading prior
// earnings to make decisions on"; Darkbloom returns only a Mac's latest 1,000 earnings, so the
// answer on day one is what Macs like this one are paid). One slim card under the Pulse on days
// 1 to 8 of a new Mac: the range of the daily pay per hour of the Macs with this chip and memory
// on the model this Mac serves, over the last week, with one tick per day. It only words the
// hourly series the network view already brings (GET /api/network/view, native/network_view.py:
// each model's `usdH`, `macs`, `method`, from the hosted file's last 168 hours): nothing is read,
// sent or counted for it. "Hide" is kept in this browser (lib/first-week-store.ts).
//
// The figures are Darkbloom's list prices on the requests the class's dedicated Macs served, per
// Mac and hour with idle time counted as $0: an estimate of what the model can pay, not what this
// Mac will earn. Only hours counted the 'loaded' way (Macs with the model loaded and serving)
// stand behind a day, and the row needs this Mac's exact class: never the same chip at another
// memory size, never a stand-in class, never a model without its own list price. Gemma 4 26B and
// GPT-OSS 20B are the models the list price is checked on; any other model is marked Rough
// (it can be off by 2x to 4x).
import { FIRST_WEEK_END_DAY, firstWeekDay } from './first-week';
import { modelLabel } from './model-label';

/** Days of the week with a reading needed before the range shows. */
export const DAY_ONE_MIN_DAYS = 4;
/** Counted hours a day needs to count (of 24). */
export const DAY_ONE_MIN_HOURS = 12;
/** Macs behind an hour (the site's floor; the view only carries such hours). */
export const DAY_ONE_MIN_MACS = 3;
/** The models whose list-price estimate was checked against paid earnings. */
const CHECKED = /^(gemma-4-26b|gpt-oss-20b)/i;

export const dayOneText = {
  title: 'Macs like yours',
  hide: 'Hide',
  hideLabel: 'Hide this card',
  rough: 'Rough',
  infoLabel: 'About this estimate',
  info: 'Estimate at list price from Macs with your chip and memory, idle time included. Not a promise. Each tick is one day.',
  roughInfo:
    'The list price for this model can be off by 2x to 4x, so treat the range as a rough guide.',
};

export type DayOneRange = {
  model: string;
  /** The model's display name. */
  label: string;
  /** Not one of the models the estimate is checked on: shown grey and marked Rough. */
  rough: boolean;
  /** Lowest and highest day, cents per hour. */
  lo: number;
  hi: number;
  /** One average per day, oldest first, cents per hour. */
  ticks: number[];
  /** Fewest and most Macs behind any counted hour. */
  macsLo: number;
  macsHi: number;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

const dayKey = (seconds: number) => {
  const d = new Date(seconds * 1000);
  return d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate();
};

/**
 * The range for the model this Mac serves, read defensively from a /api/network/view response,
 * or null: no file or class yet, no single model served, the model's row is not this Mac's exact
 * class or has no list price, or fewer than DAY_ONE_MIN_DAYS days with DAY_ONE_MIN_HOURS counted
 * hours each. The day in progress is left out.
 */
export function dayOneRange(value: unknown, now: number): DayOneRange | null {
  if (!value || typeof value !== 'object' || !finite(now)) return null;
  const v = value as {
    status?: unknown;
    start?: unknown;
    currentModel?: unknown;
    models?: unknown;
  };
  if (v.status !== 'ok' || !finite(v.start) || !Array.isArray(v.models))
    return null;
  if (typeof v.currentModel !== 'string' || !v.currentModel) return null;
  const row = (v.models as unknown[]).find(
    (m) =>
      !!m &&
      typeof m === 'object' &&
      (m as { id?: unknown }).id === v.currentModel,
  ) as
    | {
        fits?: unknown;
        priced?: unknown;
        fallback?: unknown;
        standIn?: unknown;
        usdH?: unknown;
        macs?: unknown;
        method?: unknown;
      }
    | undefined;
  if (
    !row ||
    row.fits !== true ||
    row.priced !== true ||
    row.fallback !== false ||
    row.standIn !== false ||
    !Array.isArray(row.usdH) ||
    !Array.isArray(row.macs) ||
    !Array.isArray(row.method)
  )
    return null;
  const usd: unknown[] = row.usdH;
  const macs: unknown[] = row.macs;
  const method: unknown[] = row.method;
  const today = dayKey(now);
  const days = new Map<number, { sum: number; hours: number }>();
  let macsLo = Infinity;
  let macsHi = 0;
  for (let i = 0; i < usd.length; i++) {
    const at = v.start + i * 3600;
    const u = usd[i];
    const m = macs[i];
    if (at + 3600 > now || method[i] !== 'loaded') continue;
    if (!finite(u) || u < 0 || !finite(m) || m < DAY_ONE_MIN_MACS) continue;
    const key = dayKey(at);
    if (key === today) continue;
    const day = days.get(key) ?? { sum: 0, hours: 0 };
    day.sum += u;
    day.hours += 1;
    days.set(key, day);
  }
  const kept = [...days.entries()]
    .filter(([, d]) => d.hours >= DAY_ONE_MIN_HOURS)
    .sort(([a], [b]) => a - b);
  if (kept.length < DAY_ONE_MIN_DAYS) return null;
  // Macs behind the hours of the counted days only.
  const counted = new Set(kept.map(([key]) => key));
  for (let i = 0; i < usd.length; i++) {
    const at = v.start + i * 3600;
    const m = macs[i];
    if (!counted.has(dayKey(at)) || method[i] !== 'loaded' || !finite(m))
      continue;
    if (!finite(usd[i]) || m < DAY_ONE_MIN_MACS || at + 3600 > now) continue;
    macsLo = Math.min(macsLo, m);
    macsHi = Math.max(macsHi, m);
  }
  const ticks = kept.map(([, d]) => (d.sum / d.hours) * 100);
  return {
    model: v.currentModel,
    label: modelLabel(v.currentModel),
    rough: !CHECKED.test(v.currentModel),
    lo: Math.min(...ticks),
    hi: Math.max(...ticks),
    ticks,
    macsLo: Math.floor(macsLo),
    macsHi: Math.floor(macsHi),
  };
}

/** "2 to 7 ¢/h", "about 4 ¢/h" when the days round alike, "under 1 ¢/h" under a cent. */
export function rangeText(lo: number, hi: number): string {
  const a = Math.round(lo);
  const b = Math.round(hi);
  if (b < 1) return 'under 1 ¢/h';
  return a === b ? `about ${b} ¢/h` : `${a} to ${b} ¢/h`;
}

/** "Gemma 4 26B · last week · 8 to 11 Macs". */
export function metaText(r: DayOneRange): string {
  const macs =
    r.macsLo === r.macsHi
      ? `${r.macsHi} Macs`
      : `${r.macsLo} to ${r.macsHi} Macs`;
  return `${r.label} · last week · ${macs}`;
}

/** A tick's height as a share of the tallest day, never a sliver. */
export const tickHeight = (cents: number, hi: number): number =>
  hi > 0 ? Math.max(0.12, Math.min(1, cents / hi)) : 0.12;

/**
 * What the card shows, or null: the first recorded day unknown, not within days 1 to 8, or no
 * range. `view`: the /api/network/view response.
 */
export function dayOneView({
  historyStart,
  view,
  now,
}: {
  historyStart: number | null | undefined;
  view: unknown;
  now: number;
}): (DayOneRange & { day: number }) | null {
  if (!finite(historyStart) || !finite(now)) return null;
  const day = firstWeekDay(historyStart, now);
  if (day < 1 || day >= FIRST_WEEK_END_DAY) return null;
  const range = dayOneRange(view, now);
  return range ? { ...range, day } : null;
}
