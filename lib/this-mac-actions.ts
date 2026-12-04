/** Control › Now's This Mac card (1.60, Andrew Oct 14): Restart BloomGauge, Restart Darkbloom
 * and Test my Mac together, on the Mac and the owner's phone. Mock: work/beta60/phone-items-mock.html.
 * Native: app_restart.py (BloomGauge), StallControl.ask_restart through /api/optimizer/control
 * (Darkbloom), nudge_key.py (Test my Mac). 1.62 (Andrew, polish 13): no Prepare tile; it only
 * scrolled to the model card, which says when pre-warming still needs setting up. */

export const APP_RESTART_PATH = '/api/app/restart';
export const APP_RESTART_ACTION = 'app-restart';

export type AppRestartState = 'idle' | 'waiting' | 'restarting' | 'lapsed';

export type AppRestartView = {
  state: AppRestartState;
  detail: string | null;
  updateWaiting: boolean;
  requestId: string | null;
};

const STATES: readonly AppRestartState[] = [
  'idle',
  'waiting',
  'restarting',
  'lapsed',
];

export function readAppRestart(value: unknown): AppRestartView | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    !STATES.includes(v.state as AppRestartState) ||
    !(v.detail === null || typeof v.detail === 'string') ||
    typeof v.updateWaiting !== 'boolean' ||
    !(v.requestId === null || typeof v.requestId === 'string')
  )
    return null;
  return v as AppRestartView;
}

export function appRestartRequest(requestId: string) {
  return { action: 'restart', requestId };
}

export const RESTART_APP = 'Restart BloomGauge';
export const RESTART_DARKBLOOM = 'Restart Darkbloom';

export function restartAppTitle(updateWaiting: boolean): string {
  return updateWaiting
    ? 'Restart BloomGauge and install the update?'
    : 'Restart BloomGauge?';
}

export const RESTART_APP_TEXT =
  'BloomGauge quits and opens again. Darkbloom keeps running and keeps earning. This page reconnects by itself in about 30 seconds.';

export function restartAppHint(updateWaiting: boolean): string {
  return updateWaiting ? 'Update waiting: installs on restart' : 'Quits and opens again';
}

export const BACK_SOON = 'Restarting… back in about 30 s.';
export const BACK = 'BloomGauge is back.';

/** What the row says under Restart BloomGauge, from the Mac's answer. */
export function appRestartLine(view: AppRestartView | null): string | null {
  if (!view || view.state === 'idle') return null;
  if (view.state === 'restarting') return BACK_SOON;
  return view.detail;
}

export const DARKBLOOM_HINT = 'A few minutes without work';

/** Restart Darkbloom's confirmation and reply (POST /api/optimizer/control,
 * 'restart-darkbloom': the stall ladder's restart and its budget). The same words as Why not
 * earning?'s (lib/guardian-why restartConfirmation / restartAnswer), kept here because the
 * public build has no lib/guardian-*. */
export function restartDarkbloomConfirmation(name: string): string {
  // A restart you ask for is never counted in or refused by the restart caps
  // (native/guardian_budget.py decide, person=True); the safety gates still hold it.
  return `Restart Darkbloom on ${name}? The base reward skips about one payment. BloomGauge waits if Darkbloom is busy, updating or having a problem on its side.`;
}

const rec = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const words = (v: unknown): string | null =>
  typeof v === 'string' && v.trim() ? v.trim() : null;

export function restartDarkbloomAnswer(value: unknown): {
  ok: boolean;
  text: string;
} {
  const r = rec(value) && rec(value.restart) ? value.restart : null;
  if (r?.ok === true)
    return { ok: true, text: 'Restarting · base reward skips ~1 payment' };
  return {
    ok: false,
    text:
      words(r?.reason) ??
      (rec(value) ? words(value.error) : null) ??
      'The restart wasn’t accepted. Try again in a minute.',
  };
}
