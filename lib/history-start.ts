/**
 * Why a new install's earnings charts reach back only a few hours (Slack, Oct 1).
 *
 * Darkbloom's account-earnings API returns an account's most recent 1,000 earnings and
 * nothing older: it has no paging. So BloomGauge's first sync sees about the last few hours
 * of a busy Mac (~500 paid jobs an hour), and from then on it records every credit itself.
 * Lifetime earnings and the balance come from Darkbloom's own totals: complete from the start.
 */
export const DARKBLOOM_SHARED_JOBS = 1000;

export type LedgerHour = {
  at: number;
  /** Paid jobs, base rewards excluded. */
  jobs: number;
  /** Earnings per model, base rewards included (some Monitor hours lack counts). */
  categoryJobs?: Record<string, number>;
};

export type RecordedHistory = {
  /** Where the recorded earnings history starts (Unix seconds), or null with none. */
  start: number | null;
  /** Earnings recorded here, base rewards included. */
  recorded: number;
  /** Hours the newest 1,000 of them span: Darkbloom's window at this account's pace. */
  windowHours: number | null;
};

export type HistoryStart = { start: number; windowHours: number | null };

const positive = (n: unknown) =>
  typeof n === 'number' && Number.isFinite(n) && n > 0 ? n : 0;

/** Earnings in an hour, base rewards included: Darkbloom's 1,000 counts every one. */
function hourRows(h: LedgerHour): number {
  const byModel = Object.values(h.categoryJobs ?? {}).reduce(
    (sum: number, n) => sum + positive(n),
    0,
  );
  return Math.max(byModel, positive(h.jobs));
}

/**
 * What the hourly ledger holds. `now` is when it was last confirmed (Monitor's observedAt);
 * null uses the end of the newest hour.
 */
export function recordedHistory(
  hours: readonly LedgerHour[] | null | undefined,
  start: number | null | undefined,
  now: number | null | undefined,
): RecordedHistory {
  const first =
    typeof start === 'number' && Number.isFinite(start) ? start : null;
  const rows = (hours ?? [])
    .filter((h) => Number.isFinite(h.at))
    .map((h) => ({ at: h.at, n: hourRows(h) }))
    .filter((h) => h.n > 0);
  const end =
    typeof now === 'number' && Number.isFinite(now)
      ? now
      : rows.reduce((last, h) => Math.max(last, h.at + 3600), 0);
  const newest = rows.filter((h) => h.at <= end).sort((a, b) => b.at - a.at);
  let seen = 0,
    windowHours: number | null = null;
  for (const h of newest) {
    if (seen + h.n >= DARKBLOOM_SHARED_JOBS) {
      // The rest of the 1,000 are spread through the recorded part of this hour.
      const from = Math.max(h.at, first ?? h.at),
        to = Math.max(from, Math.min(h.at + 3600, end));
      const reach = to - ((DARKBLOOM_SHARED_JOBS - seen) / h.n) * (to - from);
      windowHours = Math.max(0, end - reach) / 3600;
      break;
    }
    seen += h.n;
  }
  return {
    start: first,
    recorded: newest.reduce((sum, h) => sum + h.n, 0),
    windowHours,
  };
}

/**
 * The note under an earnings chart whose range starts before the recorded history, or null:
 * once the history covers the range, or when Darkbloom shared everything (an account with
 * at most 1,000 earnings, or none older than what was recorded here).
 */
export function historyStartNote({
  history,
  start = history?.start,
  range,
  lifetimeJobs,
}: {
  history: RecordedHistory | null | undefined;
  /** The chart's own first recorded moment; the hourly ledger's by default. */
  start?: number | null;
  range: { start: number; end: number };
  /** Darkbloom's lifetime count of the account's earnings. */
  lifetimeJobs?: number | null;
}): HistoryStart | null {
  if (
    !history ||
    start == null ||
    !Number.isFinite(start) ||
    !(range.end > range.start)
  )
    return null;
  // Hourly charts show whole hours: less than an hour missing (a tenth of a short range)
  // is not a short history.
  if (start <= range.start + Math.min(3600, (range.end - range.start) / 10))
    return null;
  const older =
    typeof lifetimeJobs === 'number' && Number.isFinite(lifetimeJobs)
      ? lifetimeJobs > Math.max(history.recorded, DARKBLOOM_SHARED_JOBS)
      : history.recorded >= DARKBLOOM_SHARED_JOBS;
  return older ? { start, windowHours: history.windowHours } : null;
}

/** "about the last 2 hours", "about the last 45 minutes", "about the last 3 days". */
export function windowLabel(hours: number): string {
  if (hours < 0.92)
    return `about the last ${Math.max(5, Math.round((hours * 60) / 5) * 5)} minutes`;
  if (hours < 1.5) return 'about the last hour';
  if (hours < 36) return `about the last ${Math.round(hours)} hours`;
  return `about the last ${Math.round(hours / 24)} days`;
}

/** The chart's start line: "Since Oct 5, 7:23 AM" (the why is behind its ⓘ). */
export function historyStartText(
  note: HistoryStart,
  date: (at: number) => string,
): string {
  return `Since ${date(note.start)}`;
}

/** Behind the ⓘ: why the chart starts there. */
export function historyStartDetail(note: HistoryStart): string {
  return (
    'Darkbloom shares only your latest 1,000 jobs' +
    (note.windowHours != null ? ` (${windowLabel(note.windowHours)})` : '') +
    ', so older history isn’t available. Lifetime totals are complete.'
  );
}
