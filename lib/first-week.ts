// The first-week card (user enablement, Oct 16: "a dismissible first-week card: what has
// unlocked and what is next, retired at day 9"). A new Mac's Overview has two things that are
// still learning: the Pulse's word, which moves from Macs like yours to this Mac's own scale at
// 24 warm hours, and the calendar's day colours, which need 7 complete days (the install day
// never completes, so they start on day 9). The card shows each as a bar, with what is left,
// and goes on day 9. It only words what the Pulse and the calendar already hold: nothing is
// read, sent or counted for it. "Hide" is kept in this browser only (lib/first-week-store.ts).
import { coloursIn, TIER_MIN_DAYS } from './daily-earnings';
import { MAC_REFERENCE_MIN_HOURS } from './pay-zones';
import { scaleHours } from './pulse-learning';

export const FIRST_WEEK_KEY = 'bloom-first-week-v1';
/** The install day is day 1 and never completes; 7 complete days later it is day 9, the first
 * with colours and an End of day rating. The card is there on days 1 to 8. */
export const FIRST_WEEK_END_DAY = TIER_MIN_DAYS + 2;

export const firstWeekText = {
  title: 'Your first week',
  day: (n: number) => `Day ${n}`,
  hide: 'Hide',
  hideLabel: 'Hide this card',
  scale: 'Rating on your Mac’s own scale',
  colours: 'Day colours and End of day rating',
  ready: 'Ready',
  scaleToGo: (hours: number) =>
    `${hours} warm ${hours === 1 ? 'hour' : 'hours'} to go`,
  limit: 'Earnings before today are limited to Darkbloom’s latest 1,000.',
  coloursToGo: (days: number) => `${days} ${days === 1 ? 'day' : 'days'} to go`,
};

export type FirstWeekRow = {
  id: 'scale' | 'colours';
  label: string;
  /** How far along, out of `need` (the bar). */
  have: number;
  need: number;
  ready: boolean;
  /** "21 warm hours to go", "6 days to go" or "Ready". */
  status: string;
  /** The same for a screen reader. */
  detail: string;
};
export type FirstWeekView = { day: number; rows: FirstWeekRow[] };

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

const startOfDay = (seconds: number) => {
  const day = new Date(seconds * 1000);
  day.setHours(0, 0, 0, 0);
  return day.getTime();
};

/** The day of the first week `now` is in, counted in local calendar days from the first recorded
 * day, which is day 1 (a 23 or 25 hour day counts once). */
export function firstWeekDay(historyStart: number, now: number): number {
  return (
    Math.round((startOfDay(now) - startOfDay(historyStart)) / 86400000) + 1
  );
}

/**
 * What the card shows, or null when it should not: the first recorded day unknown, not within
 * days 1 to 8, or nothing to count. `hours`: this Mac's own warm hours, null until the
 * collector has read them (its first snapshot after a launch holds zero, which would show a
 * bar back at the start for a few seconds). `completeDays`: the calendar's 30-day reading.
 */
export function firstWeekView({
  historyStart,
  completeDays,
  hours,
  now,
}: {
  historyStart: number | null | undefined;
  completeDays: number | null | undefined;
  hours: number | null | undefined;
  now: number;
}): FirstWeekView | null {
  if (!finite(historyStart) || !finite(now)) return null;
  const day = firstWeekDay(historyStart, now);
  if (day < 1 || day >= FIRST_WEEK_END_DAY) return null;
  const rows: FirstWeekRow[] = [];
  if (finite(hours)) {
    const need = MAC_REFERENCE_MIN_HOURS;
    const missing = scaleHours(hours);
    const have = Math.min(need, Math.max(0, Math.floor(hours)));
    rows.push({
      id: 'scale',
      label: firstWeekText.scale,
      have,
      need,
      ready: missing == null,
      status:
        missing == null
          ? firstWeekText.ready
          : firstWeekText.scaleToGo(missing),
      detail: `${have} of ${need} warm hours`,
    });
  }
  if (finite(completeDays)) {
    // One more day than the 7 complete ones: the part day the install happens on never completes.
    const need = TIER_MIN_DAYS + 1;
    const left = coloursIn(completeDays, day === 1);
    const have = Math.min(need, Math.max(0, need - left));
    const status =
      left === 0 ? firstWeekText.ready : firstWeekText.coloursToGo(left);
    rows.push({
      id: 'colours',
      label: firstWeekText.colours,
      have,
      need,
      ready: left === 0,
      status,
      detail: status,
    });
  }
  return rows.length ? { day, rows } : null;
}

/** "Hide this card", as kept in this browser: `{"hidden":true}`. Anything else is not hidden. */
export function readFirstWeekHidden(raw: string | null): boolean {
  try {
    const value: unknown = JSON.parse(raw || 'null');
    return (
      !!value &&
      typeof value === 'object' &&
      (value as { hidden?: unknown }).hidden === true
    );
  } catch {
    return false;
  }
}
export const writeFirstWeekHidden = (hidden: boolean) =>
  JSON.stringify({ hidden });
