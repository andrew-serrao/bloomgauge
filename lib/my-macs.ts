// My Macs: plain labels for one Mac's card (native/machines.py `local_summary`).
import {
  macStateFromPace,
  pauseLine,
  pauseOf,
  stateLine,
  type MacState,
  type PauseBy,
} from './glossary';

/** Hard states a Mac's summary names (native/machines.py REASONS): they outrank paid jobs in
 * the last 10 min (BK Main, Oct 6). Guardian's soft verdicts and the load error aren't here:
 * paid jobs outrank the first, and a failed load is a Mac that isn't ready (Loading). */
const HARD: Record<string, MacState> = {
  'by-you': 'Stopped',
  'by-bloomgauge': 'Stopped',
  update: 'Stopped',
  'not-running': 'Not earning',
};

// Observe mode is Manual now (Control's mode picker: Manual, Manager, Autopilot); the other
// Macs' older mode names wait for 1.63 (spec §4 All Macs).
const modes: Record<string, string> = {
  observe: 'Manual',
  demand: 'Following demand',
  week: 'Scheduled trials',
  optimize: 'Best earnings',
  combo: 'Pair trials',
};

/** What a fleet row's report says of one Mac's state (native/machines.py `local_summary`). */
export type MacReport = {
  ready: boolean;
  switching: boolean;
  ratePerHour: number | null;
  models: string[];
  /** Paid jobs in the last 10 min (beta 56); older Macs send none. */
  recentPaidJobs?: number | null;
  /** Why it isn't serving (beta 56, native/machines.py REASONS); older Macs send none. */
  reason?: string | null;
  /** Who holds its Darkbloom on purpose (native/machines.py PAUSES) while `reason` is 'by-you';
   * a Mac on an older BloomGauge sends none and reads Stopped. */
  pause?: string | null;
};

/** One Mac's state in the glossary's words (lib/glossary MAC_STATES), from its fleet row.
 * A hard state its summary names (Stopped, Not earning: HARD) comes first.
 * Warm and connected: Serving, or Idle when it had no paid job in the last 10 min (the
 * summary's recentPaidJobs, beta 56; a Mac on an older BloomGauge sends none and a zero Now
 * ¢/h reads Idle instead). Not warm yet: Loading while it names a
 * model, Stopped when it names none. A Mac not reporting is Offline; one the dashboard
 * can't reach is Can't reach. Null for rows that are not a Mac state (connecting, a changed
 * identity, a duplicate device) or a connected Mac with no report. */
export function macState(
  status: string,
  report: MacReport | null,
): MacState | null {
  if (status === 'stale') return 'Offline';
  if (status === 'unreachable') return "Can't reach";
  if (status !== 'connected' || !report) return null;
  if (report.switching) return 'Switching';
  // A hard state outranks paid jobs: stopped 3 min after a paid job is Stopped, not Serving.
  const hard = report.reason ? HARD[report.reason] : undefined;
  if (hard) return hard;
  // The one Idle test (lib/glossary macStateFromPace): warm and a zero Now ¢/h.
  if (report.ready)
    return (
      macStateFromPace(true, report.ratePerHour, report.recentPaidJobs) ??
      'Serving'
    );
  return report.models.length ? 'Loading' : 'Stopped';
}

/** Who holds this Mac's Darkbloom on purpose (Pause on battery, Pause now, an add-on), from its
 * fleet row, else null. Its state stays Stopped, which is what every other Mac and the website
 * read; the screens say Paused instead (lib/glossary pauseLine), and no "needs attention". */
export function pausedBy(
  status: string,
  report: MacReport | null,
): PauseBy | null {
  return macState(status, report) === 'Stopped' ? pauseOf(report?.pause) : null;
}

/** One Mac's state line as the screens read it: "Paused for power" while a pause on purpose
 * holds it, else its glossary word ("Serving", "Waiting for paid jobs", "Stopped"). Null for a
 * row with no state. */
export function stateText(
  status: string,
  report: MacReport | null,
): string | null {
  const by = pausedBy(status, report);
  if (by) return pauseLine(by);
  const state = macState(status, report);
  return state ? stateLine(state) : null;
}

/** This Mac's paid jobs in the last 10 min from its own summary (GET /api/machines/summary,
 * native/machines.py local_summary): the count My Macs reads for it, so
 * the Models screens take the same Serving vs Idle test. Null when unknown (a stale credit
 * feed, an unmatched Mac, an unreadable reply): Now ¢/h decides then. */
export function recentPaidJobsOf(summary: unknown): number | null {
  if (!summary || typeof summary !== 'object') return null;
  const jobs = (summary as { recentPaidJobs?: unknown }).recentPaidJobs;
  return typeof jobs === 'number' && Number.isInteger(jobs) && jobs >= 0
    ? jobs
    : null;
}

/** How long a Mac has not reported, for "Offline 2h": minutes under an hour, hours under
 * two days, then days. */
export function offlineFor(at: number, now = Date.now() / 1000): string {
  const minutes = Math.max(0, Math.floor((now - at) / 60));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

/** The Manager or mode on that Mac. Older peers send no strategy. */
export function macMode(optimizer: string, strategy?: string | null): string {
  if (optimizer === 'demand' && strategy === 'manager') return 'Manager';
  return modes[optimizer] || 'Manual';
}

/** Up to four model names, then how many more that Mac offers. */
export function macModels(
  models: string[],
  count: number | undefined,
  name: (model: string) => string,
): string {
  if (!models.length) return 'No verified model reading';
  const more = Number.isInteger(count) ? (count as number) - models.length : 0;
  const shown = models.map(name).join(' + ');
  return more > 0 ? `${shown} and ${more} more` : shown;
}

const minutes = (seconds: number) => {
  const m = Math.round(seconds / 60);
  return m === 1 ? '1 minute' : `${m} minutes`;
};
const paceWindow = (s: unknown): s is number =>
  typeof s === 'number' && Number.isInteger(s) && s >= 60 && s <= 86400;

/** One Mac's Now ¢/h window ("30 minutes"), from its summary's rateWindowSeconds; a Mac on an
 * older BloomGauge sends none and measured over 5 minutes. */
export function macPaceWindow(seconds?: number | null): string {
  return minutes(paceWindow(seconds) ? seconds : 300);
}

/** The combined Now ¢/h window, from the windows the reporting Macs used (the fleet's
 * rateWindows): "last 30 minutes", or with an older Mac's 5 too, both. None reporting (or an
 * older backend): this BloomGauge's own 30 minutes. */
export function fleetPaceWindow(windows?: number[] | null): string {
  const used = [...new Set((windows ?? []).filter(paceWindow))].sort(
    (a, b) => b - a,
  );
  if (!used.length) return 'last 30 minutes';
  const [main, ...rest] = used;
  return rest.length
    ? `last ${minutes(main)} (${rest.map(minutes).join(', ')} on a Mac with an older BloomGauge)`
    : `last ${minutes(main)}`;
}

/** "2 of 3 Macs reporting", "Both Macs reporting", "All 3 Macs reporting"; with one Mac
 * "This Mac reporting" or "This Mac not reporting yet", never "1 of 1 Macs" (UI review,
 * Oct 6). */
export function macsCount(count: number, total: number, what: string): string {
  if (total <= 1)
    return count >= 1 ? `This Mac ${what}` : `This Mac not ${what} yet`;
  if (count >= total)
    return total === 2 ? `Both Macs ${what}` : `All ${total} Macs ${what}`;
  return `${count} of ${total} Macs ${what}`;
}
