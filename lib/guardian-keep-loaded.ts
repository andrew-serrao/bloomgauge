/**
 * "Keep my model loaded" (Guardian, native/guardian_idle.py): the `keepLoaded` part of
 * GET /api/optimizer/control. Absent from builds without Guardian, where the card hides.
 */
export type KeepLoadedState =
  | 'off'
  | 'on'
  | 'pending'
  | 'saving'
  | 'restarting'
  | 'checking'
  | 'error'
  | 'unsupported';

export type KeepLoadedView = {
  enabled: boolean;
  state: KeepLoadedState;
  detail: string;
  reason: string;
  policy: { minutes: number; chosen: boolean; summary: string } | null;
  recommended: boolean;
  recommendation: string | null;
  unloads: number;
  canChange: boolean;
  lastRequestId: string | null;
  at: number;
};

const STATES: readonly string[] = [
  'off',
  'on',
  'pending',
  'saving',
  'restarting',
  'checking',
  'error',
  'unsupported',
];

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
const text = (value: unknown, limit = 600): value is string =>
  typeof value === 'string' && value.length <= limit;

/** The view from a control status (or null: no Guardian, or a reply that doesn't fit). */
export function readKeepLoaded(status: unknown): KeepLoadedView | null {
  const v = record(status) ? status.keepLoaded : null;
  if (!record(v)) return null;
  const policy = v.policy;
  const ok =
    typeof v.enabled === 'boolean' &&
    typeof v.state === 'string' &&
    STATES.includes(v.state) &&
    text(v.detail) &&
    !!v.detail &&
    text(v.reason) &&
    (policy === null ||
      (record(policy) &&
        Number.isInteger(policy.minutes) &&
        (policy.minutes as number) >= 0 &&
        typeof policy.chosen === 'boolean' &&
        text(policy.summary))) &&
    typeof v.recommended === 'boolean' &&
    (v.recommendation === null || text(v.recommendation)) &&
    Number.isInteger(v.unloads) &&
    (v.unloads as number) >= 0 &&
    typeof v.canChange === 'boolean' &&
    (v.lastRequestId === null || text(v.lastRequestId, 64)) &&
    Number.isFinite(v.at);
  return ok ? (v as KeepLoadedView) : null;
}

/** The small status next to the card's title. */
export function keepLoadedSummary(view: KeepLoadedView): string {
  switch (view.state) {
    case 'on':
      return 'On';
    case 'pending':
      return 'On · applies after a restart';
    case 'saving':
      return 'Saving…';
    case 'restarting':
      return 'Restarting Darkbloom…';
    case 'checking':
      return 'Checking…';
    case 'error':
      return 'Needs attention';
    case 'unsupported':
      return 'Unavailable';
    default:
      return view.recommended ? 'Off · recommended' : 'Off';
  }
}

/** Poll faster while a change is being saved or applied. */
export const keepLoadedBusy = (view: KeepLoadedView | null) =>
  view?.state === 'saving' || view?.state === 'restarting';

export type KeepLoadedRequest =
  | { action: 'keep-loaded'; requestId: string; enabled: boolean }
  | { action: 'keep-loaded'; requestId: string; dismiss: true };

export const keepLoadedRequest = (
  enabled: boolean,
  requestId: string,
): KeepLoadedRequest => ({ action: 'keep-loaded', requestId, enabled });

export const dismissRequest = (requestId: string): KeepLoadedRequest => ({
  action: 'keep-loaded',
  requestId,
  dismiss: true,
});
