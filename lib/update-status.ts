export type UpdateStatus = {
  requestId: string | null;
  available: boolean;
  installedVersion: string;
  automaticChecks: boolean;
  /** Check, download and install automatically (the one switch in Help). */
  automaticUpdates: boolean;
  canCheck: boolean;
  checking: boolean;
  lastCheck: number | null;
  status:
    | 'idle'
    | 'checking'
    | 'update-available'
    | 'up-to-date'
    | 'error'
    | 'blocked'
    | 'ready-to-install'
    | 'installing';
  error: string | null;
  /** Offer Restart to update: an update has waited a day, or BloomGauge's local service is
   * down (Updates.swift BloomQuietInstallPolicy.offerRestart). Older apps don't send it. */
  restartSuggested?: boolean;
  /** Where the app runs from (Updates.swift BloomAppLocation). Older apps don't send it. */
  location?: AppLocation;
};
export type AppLocation =
  | 'applications'
  | 'disk-image'
  | 'temporary'
  | 'elsewhere';
const appLocations = ['applications', 'disk-image', 'temporary', 'elsewhere'];

/** Outside Applications, Sparkle can't update the app (a disk image, a temporary copy) or may
 * not (anywhere else). The same words as Updates.swift's bloomLocationTitle,
 * bloomLocationReason and bloomLocationSteps; null in Applications. */
export function locationNotice(location: AppLocation | undefined) {
  const reason =
    location === 'disk-image'
      ? 'BloomGauge is running from its disk image, so it can’t install updates.'
      : location === 'temporary'
        ? 'macOS is running BloomGauge from a temporary copy, so it can’t install updates.'
        : location === 'elsewhere'
          ? 'BloomGauge is running from outside your Applications folder, so updates may not install.'
          : null;
  return reason
    ? {
        title: 'Move BloomGauge to your Applications folder',
        reason,
        steps: [
          'In Finder, drag BloomGauge into the Applications folder (from the disk image or your Downloads folder). If it’s already there, skip this step.',
          'Quit BloomGauge. Darkbloom keeps running.',
          'Open BloomGauge from the Applications folder.',
        ],
      }
    : null;
}

/** Restart to update's note (Updates.swift bloomRestartToUpdateNote says the same). Only
 * BloomGauge and its local service restart; Darkbloom keeps serving. */
export const restartNote =
  'BloomGauge restarts in a few seconds. Darkbloom keeps running.';

export function validUpdateStatus(value: unknown): value is UpdateStatus {
  if (!value || typeof value !== 'object') return false;
  const v = value as Record<string, unknown>;
  return (
    (v.requestId === null || typeof v.requestId === 'string') &&
    [
      'available',
      'automaticChecks',
      'automaticUpdates',
      'canCheck',
      'checking',
    ].every((key) => typeof v[key] === 'boolean') &&
    typeof v.installedVersion === 'string' &&
    v.installedVersion.length > 0 &&
    v.installedVersion.length <= 64 &&
    (v.lastCheck === null ||
      (typeof v.lastCheck === 'number' &&
        Number.isFinite(v.lastCheck) &&
        v.lastCheck > 0 &&
        v.lastCheck < 8640000000000)) &&
    typeof v.status === 'string' &&
    [
      'idle',
      'checking',
      'update-available',
      'up-to-date',
      'error',
      'blocked',
      'ready-to-install',
      'installing',
    ].includes(v.status) &&
    (v.error === null ||
      (typeof v.error === 'string' && v.error.length <= 1000)) &&
    (v.restartSuggested === undefined ||
      typeof v.restartSuggested === 'boolean') &&
    (v.location === undefined ||
      (typeof v.location === 'string' && appLocations.includes(v.location)))
  );
}
