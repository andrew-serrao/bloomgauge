export type CachePermissionResult = {
  requestId: string;
  status: 'completed' | 'cancelled' | 'failed' | 'busy' | 'unavailable';
};
export function cachePermissionResult(
  value: unknown,
  requestId: string,
): CachePermissionResult | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  return v.requestId === requestId &&
    typeof v.status === 'string' &&
    ['completed', 'cancelled', 'failed', 'busy', 'unavailable'].includes(
      v.status,
    )
    ? (v as CachePermissionResult)
    : null;
}
export function cachePermissionMessage(
  status: CachePermissionResult['status'],
): string {
  return {
    completed: 'Setup finished. Checking…',
    cancelled: 'Cancelled. Your model is unchanged.',
    failed:
      'Couldn’t change the permission; existing admin rules were left as they are. See Help & feedback.',
    busy: 'Finish the other permission dialog first.',
    unavailable: 'Open BloomGauge on your Mac to change this.',
  }[status];
}

/** The window's macOS permission dialog is open: its component writes the time it began under
 * this key and clears it when the dialog ends (components/dashboard/cache-recovery-permission.tsx),
 * so the menu bar panel can hold Stop while the Manual model controls do. A record this old was
 * left behind (the app quit with the dialog open) and means nothing. */
export const cachePermissionOpenKey = 'bloom-cache-permission-open-v1';
export const CACHE_PERMISSION_OPEN_MS = 10 * 60 * 1000;
export function cachePermissionOpen(
  raw: string | null,
  nowMs: number,
): boolean {
  const at = Number(raw);
  return (
    raw !== null &&
    Number.isFinite(at) &&
    at > 0 &&
    nowMs - at >= -5000 &&
    nowMs - at < CACHE_PERMISSION_OPEN_MS
  );
}
