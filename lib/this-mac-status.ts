// This Mac's glossary word and reason from its own summary (GET /api/machines/summary, the
// report My Macs reads for it): the base the live status builds on (lib/live-status.ts).
import { pauseOf, type MacState, type PauseBy } from './glossary';
import { macState, recentPaidJobsOf } from './my-macs';

export type ThisMacBase = {
  base: MacState | null;
  reason: string | null;
  /** Who holds Darkbloom on purpose while it is Stopped (the summary's `pause`). */
  pause: PauseBy | null;
};

export function thisMacBase(summary: unknown): ThisMacBase {
  if (typeof summary !== 'object' || summary === null)
    return { base: null, reason: null, pause: null };
  const v = summary as Record<string, unknown>;
  if (typeof v.ready !== 'boolean' || typeof v.switching !== 'boolean')
    return { base: null, reason: null, pause: null };
  const reason = typeof v.reason === 'string' && v.reason ? v.reason : null;
  const rate =
    typeof v.ratePerHour === 'number' && Number.isFinite(v.ratePerHour)
      ? v.ratePerHour
      : null;
  const models = Array.isArray(v.models)
    ? v.models.filter((m): m is string => typeof m === 'string')
    : [];
  const base = macState('connected', {
    ready: v.ready,
    switching: v.switching,
    ratePerHour: rate,
    models,
    recentPaidJobs: recentPaidJobsOf(v),
    reason,
  });
  return { base, reason, pause: base === 'Stopped' ? pauseOf(v.pause) : null };
}
