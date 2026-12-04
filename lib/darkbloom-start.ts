// Start Darkbloom from BloomGauge (Andrew, Nov 6: "there needs to be a clear way to do this in
// bloomgauge (both app and menu bar app), not having to use claude or go to the terminal").
//
// Both the app's "Darkbloom is off" banner and the menu bar's Start Darkbloom send the model
// controls' own Start (`provider-start`, native/provider_control.py). On the Mac that is
// `darkbloom start --model <its saved model>`, or `darkbloom restart` while Darkbloom serves every
// download or is enrolled in Autopilot. Darkbloom's start and restart re-enable its launch items
// (provider and watchdog) and load them, so it also comes back after the next reboot. The
// Manager stays as it was: Start picks no model and changes no mode.
import type { ManualControl } from './manual-control';

export const START_LABEL = 'Start Darkbloom';
export const STARTING_LABEL = 'Starting…';
export const OFF_TITLE = 'Darkbloom is off. This Mac isn’t earning.';
export const START_NOTE =
  'Starts Darkbloom with the model it was set to serve. No Terminal needed.';
export const START_LOST =
  'The Mac didn’t answer. Darkbloom may still be starting; this banner goes away once it runs.';

/** The provider is reported stopped in a status read within the last minute. */
export function darkbloomOff(
  manual: ManualControl | null,
  now: number = Date.now() / 1000,
): boolean {
  if (!manual || now - manual.at > 60 || manual.at - now > 5) return false;
  return manual.providerControl.status === 'stopped';
}

/** Why Start can't be sent right now, in the Mac's own words; null when it can. */
export function startBlocker(manual: ManualControl | null): string | null {
  const p = manual?.providerControl;
  if (!p) return 'Checking Darkbloom on this Mac…';
  if (p.status !== 'stopped') return null;
  if (p.canStart) return null;
  if (p.operationPending)
    return 'Waiting for the current Darkbloom command to finish.';
  return (
    p.detail ||
    'Darkbloom can’t be started from here right now. Refresh in a moment.'
  );
}

/** The model controls' Start, byte for byte as native/provider_control.admit takes it. */
export function startRequest(manual: ManualControl, requestId: string) {
  return {
    action: 'provider-start' as const,
    requestId,
    expectedProvider: manual.providerControl.version ?? '',
  };
}

/** The Mac's answer to our Start once it has one: the status of that request and its words. */
export function startResult(
  manual: ManualControl | null,
  requestId: string | null,
): { status: string; detail: string } | null {
  const r = manual?.providerControl.lastResult;
  return requestId && r && r.id === requestId
    ? { status: r.status, detail: r.detail }
    : null;
}

/** How long a Start we sent may go without its answer in a reading before it stops counting. */
export const START_ANSWER_SECONDS = 20;

/**
 * Our Start is still running: the Mac says so under our request, or we sent it under
 * START_ANSWER_SECONDS before the reading `at` and the Mac has not answered under it yet. The Mac
 * keeps one last result for every Start, Stop and Restart, so a later Stop replaces ours: without
 * the limit the banner stayed on a greyed "Starting…" from then on (Nov 9), as it did after a
 * Start that never reached the Mac.
 */
export function startWorking(
  manual: ManualControl | null,
  requestId: string | null,
  sentAt: number,
  at: number,
): boolean {
  if (!requestId) return false;
  const result = startResult(manual, requestId);
  if (result) return result.status === 'working';
  return at - sentAt < START_ANSWER_SECONDS;
}

/** The model Start brings back, for the confirm line: what Darkbloom reports, else the current. */
export function startModel(manual: ManualControl | null): string | null {
  return manual?.providerControl.model ?? manual?.currentModel ?? null;
}
