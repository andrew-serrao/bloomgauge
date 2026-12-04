// The example screens of the tour (components/dashboard/tour-screens.tsx): numbers that are
// made up on purpose, so a new Mac's empty tiles cannot break a step. These are the parts that
// are worked out rather than written: the calendar of a Mac that has earned for a month, with
// the tiers the real calendar uses (lib/daily-earnings.ts: the 25th, 50th, 75th and 90th
// percentile of the complete days). Nothing here reads this Mac or sends anything.

/** Dollars earned on 29 complete days, oldest first (made up). */
export const EXAMPLE_DAY_AMOUNTS: readonly number[] = [
  1.45, 1.2, 1.72, 1.95, 1.38, 2.1, 1.52, 1.88, 1.33, 1.66, 2.25, 1.41, 1.81,
  1.18, 1.93, 1.6, 1.29, 2.05, 1.7, 1.55, 1.9, 1.36, 2.18, 1.64, 1.24, 1.84,
  2.02, 1.48, 1.76,
];
/** What today has earned so far in the example. */
export const EXAMPLE_TODAY_AMOUNT = 1.84;

export const usd = (n: number) => `$${n.toFixed(2)}`;

export type ExampleTier = 'quiet' | 'steady' | 'good' | 'great' | 'outstanding';
export const EXAMPLE_TIERS: readonly ExampleTier[] = [
  'quiet',
  'steady',
  'good',
  'great',
  'outstanding',
];

export type ExampleDay = {
  /** The day of the month, or "Oct 17" on the first cell and the 1st. */
  label: string;
  amount: number;
  /** null: today, which has no tier yet. */
  tier: ExampleTier | null;
  today: boolean;
};
export type ExampleCalendar = {
  /** Empty cells before the first day (weeks start on Monday). */
  offset: number;
  days: ExampleDay[];
  summary: string;
  legend: { tier: ExampleTier; text: string }[];
};

const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];
const percentile = (sorted: number[], p: number) =>
  sorted[Math.min(sorted.length - 1, Math.floor(p * sorted.length))];

/** The 30-day calendar of a Mac that has earned for a month, ending on `today`. */
export function exampleCalendar(today: Date): ExampleCalendar {
  const amounts = EXAMPLE_DAY_AMOUNTS;
  const sorted = [...amounts].sort((a, b) => a - b);
  const [p25, p50, p75, p90] = [0.25, 0.5, 0.75, 0.9].map((p) =>
    percentile(sorted, p),
  );
  const tierOf = (amount: number): ExampleTier =>
    amount < p25
      ? 'quiet'
      : amount < p50
        ? 'steady'
        : amount < p75
          ? 'good'
          : amount < p90
            ? 'great'
            : 'outstanding';
  const count = amounts.length + 1;
  const days: ExampleDay[] = [];
  for (let i = 0; i < count; i++) {
    const date = new Date(
      today.getFullYear(),
      today.getMonth(),
      today.getDate() - (count - 1 - i),
    );
    const last = i === count - 1;
    const amount = last ? EXAMPLE_TODAY_AMOUNT : amounts[i];
    days.push({
      label:
        i === 0 || date.getDate() === 1
          ? `${MONTHS[date.getMonth()]} ${date.getDate()}`
          : String(date.getDate()),
      amount,
      tier: last ? null : tierOf(amount),
      today: last,
    });
  }
  const first = new Date(
    today.getFullYear(),
    today.getMonth(),
    today.getDate() - (count - 1),
  );
  const total = days.reduce((sum, day) => sum + day.amount, 0);
  const average = amounts.reduce((sum, n) => sum + n, 0) / amounts.length;
  return {
    offset: (first.getDay() + 6) % 7,
    days,
    summary: `${usd(total)} recorded in range · ${amounts.length} complete days · ${usd(average)} / day average`,
    legend: [
      { tier: 'quiet', text: `Under ${usd(p25)}` },
      { tier: 'steady', text: `${usd(p25)}+ steady` },
      { tier: 'good', text: `${usd(p50)}+ good` },
      { tier: 'great', text: `${usd(p75)}+ great` },
      { tier: 'outstanding', text: `${usd(p90)}+ outstanding` },
    ],
  };
}

/** The three models of the example Model demand card and the Control card, best pay first. */
export type ExampleModel = {
  name: string;
  /** Swatch: which of the example colours. */
  color: 'blue' | 'purple' | 'amber';
  tag: string;
  zone: 'quiet' | 'fair' | 'good' | 'great';
  zoneLabel: string;
  pay: string;
  /** Where "now" and "usual" sit on the bar, in percent. */
  now: number;
  usual: number;
  sub: string;
};
export const EXAMPLE_MODELS: readonly ExampleModel[] = [
  {
    name: 'Gemma 4 26B',
    color: 'blue',
    tag: 'serving · Recommended',
    zone: 'good',
    zoneLabel: 'Good',
    pay: '≈$0.081/h',
    now: 52,
    usual: 44,
    sub: 'Load 0.41 · good from 0.17',
  },
  {
    name: 'Qwen 3.8 27B',
    color: 'purple',
    tag: '',
    zone: 'fair',
    zoneLabel: 'Fair',
    pay: '≈$0.052/h',
    now: 30,
    usual: 34,
    sub: 'Load 0.22 · good from 0.43',
  },
  {
    name: 'GPT-OSS 20B',
    color: 'amber',
    tag: '',
    zone: 'quiet',
    zoneLabel: 'Quiet',
    pay: '≈$0.011/h',
    now: 8,
    usual: 20,
    sub: 'Load 0.06 · fair from 0.1',
  },
];

/** The six lights of a model switch, in order (lib/switch-readout.ts). */
export const EXAMPLE_LIGHTS: readonly {
  name: string;
  state: 'ok' | 'work' | '';
}[] = [
  { name: 'Check', state: 'ok' },
  { name: 'Restart', state: 'ok' },
  { name: 'Loading', state: 'ok' },
  { name: 'Network', state: 'ok' },
  { name: 'Test', state: 'work' },
  { name: 'Earn', state: '' },
];
