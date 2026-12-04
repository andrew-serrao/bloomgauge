/**
 * How long ago a reading arrived, for the "· 47 min ago" after a source, a sync or a saved
 * reading (components/dashboard/shared.tsx `age`, used across the app). Minutes become hours
 * and hours days, in the app's existing style (lib/guardian-why.ts agoText): a saved reading
 * two days old read "2844m ago" before (UI review, Oct 6).
 *
 *   'Not received'  no reading yet
 *   'Just now'      under 10 s (or a clock a little ahead)
 *   '45s ago'       under 2 min
 *   '47 min ago'    under an hour
 *   '2 h ago'       under 48 hours
 *   '3 days ago'    after that
 */
export function ageText(
  at: number | null | undefined,
  now: number = Date.now() / 1000,
): string {
  if (at == null || !Number.isFinite(at) || !Number.isFinite(now))
    return 'Not received';
  const s = now - at;
  if (s < 10) return 'Just now';
  if (s < 120) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 48 * 3600) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} days ago`;
}
