/**
 * When BloomGauge has no record for part of an earnings period.
 *
 * A period's dollar total adds up only the credits BloomGauge recorded. While the app is
 * quit (or the Mac asleep) it records nothing, and Darkbloom's earnings feed holds just the
 * newest 1,000 credits with no way to ask for older ones, so the credits of a long gap can't
 * be fetched afterwards. The total is then a lower bound: "≥ $2.05*" with how much time is
 * missing (JMe, Oct 26: $2.05 here against $8.07 on the console for the same 24 hours, because
 * the app had been quit and not just closed).
 *
 * One thing can still be said about a gap: the feed carries the account's lifetime total, so
 * how much was earned across it is known as one amount (native/earnings_gaps.py). That amount
 * has no hour and no model, so it joins a period's total only when the whole gap lies inside
 * the period, and never in a total filtered to one model.
 */
export type TimeSpan = { start: number; end: number };

/** A coverage gap; `usd` is what the lifetime total says was earned in it, when that is known. */
export type CoverageGap = TimeSpan & { usd?: number };

export type EarningsCoverage = {
  /** Seconds of the period with no credit record and no recovered amount. */
  missingSeconds: number;
  /** Enough is missing that the total is a lower bound: show "≥" and the asterisk. */
  partial: boolean;
  /** Dollars earned in gaps that lie wholly inside the period: added to its total. */
  recoveredUsd: number;
  /** The time those gaps span. */
  recoveredSeconds: number;
};

/** Less than this is settlement and polling lag, not a gap worth a flag on the total. */
export const MIN_MISSING_SECONDS = 300;

/** A recovered amount smaller than a cent isn't worth a line of its own. */
export const MIN_RECOVERED_USD = 0.005;

const finite = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);

type Span = [number, number];

/** Overlapping spans merged, in order. */
function merged(spans: Span[]): Span[] {
  const out: Span[] = [];
  for (const [start, end] of [...spans].sort((a, b) => a[0] - b[0])) {
    const last = out.at(-1);
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else out.push([start, end]);
  }
  return out;
}

const total = (spans: Span[]) =>
  spans.reduce((sum, [start, end]) => sum + (end - start), 0);

/** `spans` (merged) without the parts inside `cut` (merged). */
function without(spans: Span[], cut: Span[]): Span[] {
  const out: Span[] = [];
  for (const [from, to] of spans) {
    let at = from;
    for (const [start, end] of cut) {
      if (end <= at || start >= to) continue;
      if (start > at) out.push([at, start]);
      at = Math.max(at, end);
    }
    if (at < to) out.push([at, to]);
  }
  return out;
}

/** Coverage for a period with `seconds` of missing time and nothing recovered. */
export function missingCoverage(seconds: number): EarningsCoverage {
  const missingSeconds = finite(seconds) && seconds > 0 ? seconds : 0;
  return {
    missingSeconds,
    partial: missingSeconds >= MIN_MISSING_SECONDS,
    recoveredUsd: 0,
    recoveredSeconds: 0,
  };
}

/**
 * How much of `period` falls inside the recorded coverage gaps (the snapshot's
 * `coverageIntervals`: each is a stretch with no credit record). Overlapping gaps count
 * once. A bare gap count without intervals can't say where the gap is, so it isn't read here.
 *
 * A gap with `usd` that lies wholly inside the period is not missing: its amount is in
 * `recoveredUsd` for the caller to add to the total. A gap that crosses the period's edge
 * keeps its in-period time as missing (how much of its amount fell inside is unknown), and
 * `recover` false (a total filtered to one model) counts every gap as missing.
 */
export function earningsCoverage(
  period: TimeSpan,
  gaps: readonly CoverageGap[] | null | undefined,
  recover = true,
): EarningsCoverage {
  const missing: Span[] = [];
  const recovered = new Map<string, Span>();
  let recoveredUsd = 0;
  for (const gap of gaps ?? []) {
    if (!gap || !finite(gap.start) || !finite(gap.end)) continue;
    const start = Math.max(gap.start, period.start);
    const end = Math.min(gap.end, period.end);
    if (end <= start) continue;
    const whole = gap.start >= period.start && gap.end <= period.end;
    if (recover && whole && finite(gap.usd) && gap.usd >= 0) {
      const key = `${gap.start}:${gap.end}`;
      if (!recovered.has(key)) {
        recovered.set(key, [start, end]);
        recoveredUsd += gap.usd;
      }
    } else {
      missing.push([start, end]);
    }
  }
  const spans = merged([...recovered.values()]);
  const result = missingCoverage(total(without(merged(missing), spans)));
  return {
    ...result,
    recoveredUsd,
    recoveredSeconds: total(spans),
  };
}

/** Whether a period's total includes an amount recovered from the lifetime total, worth saying. */
export const hasRecovered = (coverage: EarningsCoverage | null | undefined) =>
  !!coverage && coverage.recoveredUsd >= MIN_RECOVERED_USD;

/** "5 min", "35 min", "17 h", "1.5 days": the missing time as a person would say it. */
export function missingTimeLabel(seconds: number): string {
  const minutes = Math.max(0, seconds) / 60;
  if (minutes < 90) return `${Math.max(5, Math.round(minutes / 5) * 5)} min`;
  const hours = minutes / 60;
  if (hours < 36) return `${Math.round(hours)} h`;
  return `${Math.round(hours / 12) / 2} days`;
}

/** What the asterisk on a lower-bound total points to: "No data for ~17 h of the last 24 h". */
export function partialTotalNote(
  missingSeconds: number,
  period: string,
): string {
  return `No data for ~${missingTimeLabel(missingSeconds)} of ${period}`;
}

/** Behind an ⓘ: why the total is "at least" and why the money can't be added later. */
export const PARTIAL_TOTAL_DETAIL =
  'BloomGauge counts earnings only while it runs. Money earned while it was closed or the Mac was asleep can’t be added later, so the real total is at least this much.';

/**
 * Under a total that includes an amount recovered from the lifetime total: how much, and
 * for how long. `money` is the amount as the page writes dollars ("$5.99").
 */
export function recoveredTotalNote(money: string, seconds: number): string {
  return `Includes ${money} earned while BloomGauge wasn’t recording (~${missingTimeLabel(seconds)}, not split by hour or model)`;
}

/** Behind an ⓘ: where that amount comes from and why the chart and the model list don't show it. */
export const RECOVERED_TOTAL_DETAIL =
  'BloomGauge wasn’t recording for part of this period. Darkbloom’s lifetime total says how much was earned meanwhile, so that amount is added to the total as one number. It can’t be placed in an hour or on a model, so the chart and the model list don’t show it.';
