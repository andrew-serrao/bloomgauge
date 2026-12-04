/**
 * Darkbloom Autopilot earnings (GET /api/autopilot/earnings, native/autopilot_compare.py and
 * native/autopilot_floor.py): this Mac's paid work since joining, and the honest "Is Autopilot
 * earning you more?" comparison with what BloomGauge's Manager would have earned on the same
 * minutes. Absent (404) from builds without it and empty for a Mac not in Autopilot: then
 * nothing shows.
 *
 * No earnings-floor estimate (Oct 7): Strategy Lab found no Autopilot floor in Darkbloom's code
 * or release notes. The reply still carries `floor` (the joining snapshot and since-joining
 * facts come in it); its estimate, multiplier and rulesPublished are read but not shown.
 * Beta 58 (Andrew's Autopilot pivot, Oct 8): Darkbloom's floor as Darkbloom computes it
 * (`floor.darkbloom`, native/autopilot_floor.py program; PR #1392) is shown, as an estimate.
 *
 * Copy rules: plain words, every estimate says so, ranges instead of single numbers where the
 * data is uncertain, no promises.
 */
import { modelLabel } from './model-label';

export type FloorWindow = {
  days: number;
  daysWithData: number;
  usdPerDay: number | null;
};

export type FloorView = {
  multiplier: number;
  rulesPublished: boolean;
  baseline: FloorWindow[];
  estimate: { low: number; high: number } | null;
  sinceJoining: {
    days: number;
    usdPerDay: number | null;
    todayUsd: number | null;
  };
  readyShare: number | null;
  macos: {
    version: string | null;
    major: number | null;
    meets: boolean | null;
  };
  /** Beta 58: Darkbloom's floor (absent from older builds, null once it's over). */
  darkbloom?: DarkbloomFloor | null;
};

/** Darkbloom's Autopilot floor (native/autopilot_floor.py program), money in micro-USD. 'new':
 * Darkbloom sets it from Macs like this one; 'thin': BloomGauge saw too little of the week
 * before joining. Neither has a number. */
export type DarkbloomFloor = {
  status: 'ok' | 'new' | 'thin';
  sevenDayMicro: number | null;
  dailyMicro: number | null;
  coverage: number;
  approximate: boolean;
  todayUtcMicro: number | null;
  dueTodayMicro: number | null;
  endsAt: number;
};

export type CompareStatus =
  | 'too-early'
  | 'tentative'
  | 'verdict'
  | 'unavailable';
export type CompareDirection = 'autopilot' | 'manager' | 'even';

export type CompareDay = {
  date: string;
  readyHours: number;
  coverage: number;
  autopilotUsd: number;
  managerUsd: number;
  paidUsd: number;
  baseUsd: number;
  counted: boolean;
};

export type CompareView = {
  status: CompareStatus;
  reason: string | null;
  direction: CompareDirection | null;
  days: number;
  daysNeeded: number;
  tentativeDays: number;
  small: boolean;
  homes: string[];
  autopilotUsdPerDay: number | null;
  managerUsdPerDay: number | null;
  differenceUsdPerDay: number | null;
  readyHoursPerDay: number | null;
  baseUsdPerDay: number | null;
  coverage: number | null;
  extrapolatedShare: number | null;
  /** Share of ready time with no model loaded (it counts against Autopilot). */
  emptyShare: number | null;
  /** Base rewards that no-model time lost, a day (this Mac's tier; estimated). */
  baseLostUsdPerDay: number | null;
  /** This Mac's real pay over what the curve said, over the 14 days before joining. */
  calibrationRatio: number | null;
  range: { low: number; high: number } | null;
  shared: {
    model: string;
    hours: number;
    share: number | null;
    costLow: number | null;
    costHigh: number | null;
    realizedUsd: number;
    gemmaAloneUsd: number | null;
  } | null;
  daily: CompareDay[];
};

export type AutopilotEarningsView =
  | { enrolled: false; at: number }
  | {
      enrolled: true;
      at: number;
      phase: string | null;
      since: number | null;
      exact: boolean;
      floor: FloorView | null;
      compare: CompareView | null;
    };

const STATUSES: readonly string[] = [
  'too-early',
  'tentative',
  'verdict',
  'unavailable',
];
const DIRECTIONS: readonly string[] = ['autopilot', 'manager', 'even'];

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const numOrNull = (v: unknown) => v === null || num(v);
const count = (v: unknown) => Number.isInteger(v) && (v as number) >= 0;
const text = (v: unknown, limit = 200): v is string =>
  typeof v === 'string' && v.length <= limit;
const range = (v: unknown) =>
  v === null || (record(v) && num(v.low) && num(v.high) && v.low <= v.high);

function darkbloomOk(d: unknown): d is DarkbloomFloor | null | undefined {
  if (d === undefined || d === null) return true;
  return (
    record(d) &&
    (d.status === 'ok' || d.status === 'new' || d.status === 'thin') &&
    numOrNull(d.sevenDayMicro) &&
    numOrNull(d.dailyMicro) &&
    num(d.coverage) &&
    typeof d.approximate === 'boolean' &&
    numOrNull(d.todayUtcMicro) &&
    numOrNull(d.dueTodayMicro) &&
    num(d.endsAt) &&
    (d.status !== 'ok') === (d.dailyMicro === null)
  );
}

function floorOk(f: unknown): f is FloorView {
  if (!record(f)) return false;
  const since = f.sinceJoining;
  const macos = f.macos;
  return (
    num(f.multiplier) &&
    typeof f.rulesPublished === 'boolean' &&
    Array.isArray(f.baseline) &&
    f.baseline.length <= 3 &&
    f.baseline.every(
      (w) =>
        record(w) &&
        count(w.days) &&
        count(w.daysWithData) &&
        numOrNull(w.usdPerDay),
    ) &&
    range(f.estimate) &&
    record(since) &&
    count(since.days) &&
    numOrNull(since.usdPerDay) &&
    numOrNull(since.todayUsd) &&
    numOrNull(f.readyShare) &&
    record(macos) &&
    (macos.version === null || text(macos.version, 32)) &&
    numOrNull(macos.major) &&
    (macos.meets === null || typeof macos.meets === 'boolean') &&
    darkbloomOk(f.darkbloom)
  );
}

function compareOk(c: unknown): c is CompareView {
  if (!record(c)) return false;
  const shared = c.shared;
  return (
    text(c.status) &&
    STATUSES.includes(c.status) &&
    (c.reason === null || text(c.reason, 40)) &&
    (c.direction === null ||
      (text(c.direction) && DIRECTIONS.includes(c.direction))) &&
    count(c.days) &&
    count(c.daysNeeded) &&
    count(c.tentativeDays) &&
    typeof c.small === 'boolean' &&
    Array.isArray(c.homes) &&
    c.homes.every((h) => text(h, 512)) &&
    [
      c.autopilotUsdPerDay,
      c.managerUsdPerDay,
      c.differenceUsdPerDay,
      c.readyHoursPerDay,
      c.baseUsdPerDay,
      c.coverage,
      c.extrapolatedShare,
      c.emptyShare,
      c.baseLostUsdPerDay,
      c.calibrationRatio,
    ].every(numOrNull) &&
    range(c.range) &&
    (shared === null ||
      (record(shared) &&
        text(shared.model, 512) &&
        num(shared.hours) &&
        numOrNull(shared.share) &&
        numOrNull(shared.costLow) &&
        numOrNull(shared.costHigh) &&
        num(shared.realizedUsd) &&
        numOrNull(shared.gemmaAloneUsd))) &&
    Array.isArray(c.daily) &&
    c.daily.length <= 62 &&
    c.daily.every(
      (d) =>
        record(d) &&
        text(d.date, 10) &&
        [
          d.readyHours,
          d.coverage,
          d.autopilotUsd,
          d.managerUsd,
          d.paidUsd,
          d.baseUsd,
        ].every(num) &&
        typeof d.counted === 'boolean',
    )
  );
}

/** The view, or null when the reply doesn't fit (the section then hides). */
export function readAutopilotEarnings(
  value: unknown,
): AutopilotEarningsView | null {
  if (!record(value) || !num(value.at)) return null;
  if (value.enrolled === false) return { enrolled: false, at: value.at };
  if (value.enrolled !== true) return null;
  const ok =
    (value.phase === null || text(value.phase, 20)) &&
    numOrNull(value.since) &&
    (value.exact === undefined || typeof value.exact === 'boolean') &&
    (value.floor === null || floorOk(value.floor)) &&
    (value.compare === null || compareOk(value.compare));
  if (!ok) return null;
  return {
    enrolled: true,
    at: value.at,
    phase: (value.phase as string | null) ?? null,
    since: (value.since as number | null) ?? null,
    exact: value.exact === true,
    floor: (value.floor as FloorView | null) ?? null,
    compare: (value.compare as CompareView | null) ?? null,
  };
}

/** Anything to show: in Autopilot, with the snapshot BloomGauge keeps from joining. */
export const showsEarnings = (
  v: AutopilotEarningsView | null,
): v is Extract<AutopilotEarningsView, { enrolled: true }> =>
  !!v && v.enrolled && (!!v.floor || !!v.compare);

/** $1.44, −$0.08 (to the cent; −$0.00 reads as $0.00). */
export function usd(n: number) {
  const cents = Math.round(Math.abs(n) * 100);
  return `${n < 0 && cents ? '−' : ''}$${(cents / 100).toFixed(2)}`;
}

/** +$0.20 / −$0.08 / $0.00 */
export const signedUsd = (n: number) =>
  (Math.round(n * 100) > 0 ? '+' : '') + usd(n);

const percent = (share: number) => `${Math.round(share * 100)}%`;
const hours = (h: number) =>
  h < 1 ? `${Math.max(1, Math.round(h * 60))} min` : `${h.toFixed(1)} h`;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

// ---- since joining ------------------------------------------------------------------------

export function sinceJoiningHeadline(f: FloorView): string {
  const s = f.sinceJoining;
  return s.days && s.usdPerDay !== null
    ? `${usd(s.usdPerDay)} a day from paid work`
    : 'No full day yet';
}

/** Since when, full days and readiness: what is known. `when` formats a Unix time (the
 * joining moment). */
export function sinceJoiningDetail(
  v: Extract<AutopilotEarningsView, { enrolled: true }>,
  when: (seconds: number) => string,
): string {
  const f = v.floor as FloorView;
  const parts: string[] = [];
  if (v.since !== null)
    parts.push(
      v.exact
        ? `In Autopilot since ${when(v.since)}`
        : `BloomGauge first saw Autopilot on ${when(v.since)}`,
    );
  if (f.sinceJoining.days) parts.push(plural(f.sinceJoining.days, 'full day'));
  if (f.readyShare !== null)
    parts.push(`ready to serve ${percent(f.readyShare)} of the time`);
  return parts.join(' · ');
}

// ---- Darkbloom's floor (beta 58) --------------------------------------------------------------

const micro = (n: number) => usd(n / 1e6);

/** The floor shown, or null: none from an older build, once it's over, or when the view is
 * read after its end (endsAt). */
export function darkbloomFloor(
  f: FloorView | null,
  now: number,
): DarkbloomFloor | null {
  const d = f?.darkbloom;
  return d && now < d.endsAt ? d : null;
}

/** "About $1.10 a day · until Nov 7" (estimated); no number for a new Mac or a thin week. */
export function floorHeadline(d: DarkbloomFloor): string {
  if (d.status === 'new') return 'Set by Darkbloom from Macs like yours';
  if (d.status === 'thin') return 'Not enough data to estimate';
  return `About ${micro(d.dailyMicro as number)} a day · until Nov 7`;
}

/** One short line: today (UTC) against it. */
export function floorDetail(d: DarkbloomFloor): string {
  if (d.status !== 'ok' || d.todayUtcMicro === null) return '';
  return d.dueTodayMicro
    ? `Today (UTC): ${micro(d.todayUtcMicro)} so far, ${micro(d.dueTodayMicro)} under it`
    : `Today (UTC): ${micro(d.todayUtcMicro)} so far, at or over it`;
}

/** Behind the ⓘ: what it is, the conditions, and how sure the number is. `exact`: BloomGauge
 * saw this Mac join (else the joining time is its first sighting). */
export function floorInfo(d: DarkbloomFloor, exact: boolean): string {
  const parts = [
    'Darkbloom’s offer: 110% of this Mac’s paid work in the 7 days before it joined Autopilot, divided by 7. When a UTC day’s paid work is below it, Darkbloom says it tops the day up, on days with Autopilot on, macOS 27, 2+ models and 90% uptime, until Nov 7 and while its pool lasts.',
  ];
  if (d.status === 'new')
    parts.push(
      'For a Mac with under 7 days of history, Darkbloom uses Macs like it, which BloomGauge can’t see.',
    );
  else if (d.status === 'thin')
    parts.push(
      'BloomGauge didn’t see enough of this Mac’s week before it joined to estimate it.',
    );
  else {
    parts.push('Estimated by BloomGauge from this Mac’s own records.');
    if (!exact) parts.push('It depends on when you first joined.');
    if (d.approximate)
      parts.push(
        `BloomGauge saw ${percent(d.coverage)} of that week, so it may be low.`,
      );
  }
  return parts.join(' ');
}

// ---- the comparison -----------------------------------------------------------------------

export function compareHeadline(c: CompareView): string {
  if (c.status === 'unavailable') return "Can't compare yet";
  if (c.status === 'too-early') return 'Too early to tell';
  const verdict = c.status === 'verdict';
  if (c.direction === 'autopilot')
    return verdict
      ? 'Autopilot is earning more'
      : 'Early estimate: Autopilot ahead';
  if (c.direction === 'manager')
    return verdict
      ? 'The Manager would likely have earned more'
      : 'Early estimate: the Manager ahead';
  return verdict
    ? 'No clear difference'
    : 'Early estimate: no clear difference';
}

function waitText(c: CompareView) {
  return c.small
    ? `a verdict after about ${c.daysNeeded} (this Mac's daily pay is small, so it takes longer)`
    : `a verdict after about ${c.daysNeeded}`;
}

/** The numbers behind the headline, or why there are none yet. */
export function compareDetail(c: CompareView): string {
  if (c.status === 'unavailable')
    return "BloomGauge needs a few days of this Mac's own pay on its usual model from before it joined to estimate what the Manager would have earned.";
  if (c.status === 'too-early' || c.range === null)
    return `${c.days ? plural(c.days, 'full day') + ' so far' : 'No full day yet'}. First numbers after ${c.tentativeDays} full days, ${waitText(c)}.`;
  const a = c.autopilotUsdPerDay as number;
  const m = c.managerUsdPerDay as number;
  const d = c.differenceUsdPerDay as number;
  const days =
    c.status === 'tentative'
      ? `${c.days} of ${c.daysNeeded} days`
      : plural(c.days, 'day');
  return `Autopilot ${usd(a)} a day · Manager estimate ${usd(m)} · difference ${signedUsd(d)} a day (90% range ${signedUsd(c.range.low)} to ${signedUsd(c.range.high)}) · ${days}`;
}

function homesText(homes: string[]) {
  if (!homes.length) return 'its own model';
  if (homes.length === 1) return `its own model (${modelLabel(homes[0])})`;
  return `its own models (${homes.map(modelLabel).join(', ')})`;
}

/** Footnotes: base rewards, gemma sharing memory, coverage, and the method in one line. */
export function compareNotes(c: CompareView): string[] {
  const notes: string[] = [];
  if (c.baseUsdPerDay !== null && c.status !== 'unavailable')
    notes.push(
      `Base rewards: ${usd(c.baseUsdPerDay)} a day for the account, on top of both and not compared.`,
    );
  if (
    c.baseLostUsdPerDay !== null &&
    c.baseLostUsdPerDay >= 0.005 &&
    c.status !== 'unavailable'
  )
    notes.push(
      `Base rewards lost to time with no model loaded: about ${usd(c.baseLostUsdPerDay)} a day (estimated).`,
    );
  const s = c.shared;
  if (s && s.hours >= 0.05) {
    const share =
      s.share !== null ? ` (${percent(s.share)} of ready time)` : '';
    const cost =
      s.costLow !== null && s.costHigh !== null
        ? usd(s.costLow) === usd(s.costHigh)
          ? `: about ${usd(s.costHigh)} less (estimated)`
          : `: about ${usd(s.costLow)}–${usd(s.costHigh)} less (estimated)`
        : '';
    notes.push(
      `${modelLabel(s.model)} shared memory with another model for ${hours(s.hours)}${share}. On Macs like yours it earns about half while sharing${cost}.`,
    );
  }
  if (c.coverage !== null && c.coverage < 0.9 && c.status !== 'unavailable')
    notes.push(
      `The Manager estimate covers ${percent(c.coverage)} of ready time; the rest counts on neither side.`,
    );
  if (
    c.emptyShare !== null &&
    c.emptyShare >= 0.05 &&
    c.status !== 'unavailable'
  )
    notes.push(
      `No model was loaded for ${percent(c.emptyShare)} of ready time. That counts against Autopilot here: the Manager estimate assumes its model stays loaded.`,
    );
  if (c.extrapolatedShare !== null && c.extrapolatedShare > 0.2)
    notes.push(
      'Network demand has often been outside what this Mac saw before joining, so the Manager estimate is less certain.',
    );
  if (c.status !== 'unavailable') {
    const ready =
      c.readyHoursPerDay !== null
        ? `the ${c.readyHoursPerDay.toFixed(1)} h a day Darkbloom was running and connected`
        : 'the time Darkbloom was running and connected';
    notes.push(
      `Both sides count the same minutes: ${ready} (asleep, offline and restart time count on neither). Manager estimate: what BloomGauge's Manager would have earned with ${homesText(c.homes)}, from this Mac's pay before it joined, matched to its last 14 days. Past weeks aren't compared: demand per Mac keeps changing.`,
    );
  }
  return notes;
}
