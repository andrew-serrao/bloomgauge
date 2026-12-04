import { readDarkbloomSetup } from './darkbloom-setup';

export type BloomTone = 'green' | 'yellow' | 'red' | 'neutral' | 'purple';
export type BloomHealthSnapshot = {
  at: number;
  earnings?: {
    status: string;
    updatedAt: number | null;
    error?: string | null;
    /** The collector's earnings poll interval (live_earnings.POLL_SECONDS). */
    pollSeconds?: number;
  };
  provider?: {
    online: boolean;
    tracking?: { counting?: boolean; detail?: string };
  };
  pulse?: { status: string };
  /** The "Finish setting up Darkbloom" card (native/darkbloom_setup.py). */
  darkbloomSetup?: unknown;
};
export type BloomHealth = {
  tone: BloomTone;
  detail: string;
  urgent?: boolean;
  /** The switch readout's own answer (1.61 G3): shown at once, never held back by the
   * presentation grace period, so the header agrees with the Control card. */
  immediate?: boolean;
  /** Replaces the tone's usual label (a steady pause is not "Paused" or "Background"). */
  label?: string;
};

// Statistics pauses that last as long as the Mac's situation does, not an update in
// progress: Darkbloom unloaded an idle model, a 3+ model Mac waiting for work, per-model
// statistics on a 3+ model set, or a Mac not matched to the provider roster. The backend
// sends no reason code (tracking.status is only 'paused'), so these read its fixed details
// (native/model_readiness.py, provider_reporting.py; pinned by lib/bloom-status.test.mjs).
export const steadyPauseDetails = [
  "isn't loaded right now",
  // 59: a pair with one model loaded keeps its readings ("Counting X only · Y isn't loaded.").
  "isn't loaded.",
  'Not loaded now:',
  'are loaded yet',
  'waiting to observe fresh serving output',
  'Per-model statistics need one model or a pair',
  'to the provider roster',
  'cleared this Mac to serve',
];

/** The backend's reason when statistics pause for a steady state; null otherwise. */
export function steadyPause(data: BloomHealthSnapshot): string | null {
  const tracking = data.provider?.tracking;
  const detail = typeof tracking?.detail === 'string' ? tracking.detail : '';
  if (
    tracking?.counting === false &&
    steadyPauseDetails.some((d) => detail.includes(d))
  )
    // In the glossary's words (glossary.ts countingText): "Counting paused · …".
    return detail.replace(/^(\s*)statistics paused/i, '$1Counting paused');
  if (tracking?.counting !== false && data.pulse?.status === 'unmatched')
    return 'Pace waits until Darkbloom matches this Mac to its session.';
  return null;
}
/** The switch readout's header light (lib/switch-readout.ts headerLight): Ready, Switching,
 * Checking or Not ready. Passed in only while a fresh readout exists; null keeps the
 * older rules below. */
export type ReadoutLight = {
  tone: 'ok' | 'work' | 'hold' | 'bad' | 'idle';
  text: string;
};
const GREEN_DETAIL =
  'Dashboard and confirmed earnings readings are current. Green does not mean paid work is arriving or guarantee earnings.';
function readoutHealth(light: ReadoutLight, error: string): BloomHealth {
  const label = light.text;
  switch (light.tone) {
    case 'work':
      return {
        tone: 'purple',
        label,
        immediate: true,
        detail: 'A model switch is running. Control → Now shows each step.',
      };
    case 'bad':
      return {
        tone: 'red',
        label,
        immediate: true,
        detail:
          'No model is ready to earn yet. Control → Now shows which light is red.',
      };
    case 'idle':
      return {
        tone: 'neutral',
        label,
        immediate: true,
        detail:
          'Waiting for fresh model readings. Nothing shows as ready or not ready until they arrive.',
      };
    case 'hold':
      return {
        tone: 'yellow',
        label,
        immediate: true,
        detail: 'A model change is waiting. Control → Now says why.',
      };
    default:
      return {
        tone: 'green',
        label,
        immediate: true,
        detail: error
          ? `A refresh was interrupted; retrying automatically. The last confirmed readings are still recent. ${error}`
          : GREEN_DETAIL,
      };
  }
}
export type BloomStatusState = {
  tone: BloomTone;
  candidate: BloomTone;
  since: number;
  settled?: boolean;
};

/** Presentation only. Never feed this grace period into model/control guards.
 * `readout` (1.61 G3): the switch readout's header light while a fresh one exists. It
 * answers "is a model ready?" in place of the older provider, statistics and Pulse
 * checks below; BloomGauge's own freshness checks above it still come first. */
export function bloomHealth(
  data: BloomHealthSnapshot | null,
  now: number,
  startedAt: number,
  error: string,
  paused: boolean,
  visible: boolean,
  readout: ReadoutLight | null = null,
): BloomHealth {
  if (paused || !visible)
    return {
      tone: 'neutral',
      detail: paused
        ? 'This view is paused. Collection and the Manager continue independently.'
        : 'This view is in the background. It will refresh when you return.',
    };
  if (!data)
    return {
      tone: now - startedAt >= 60 ? 'red' : 'yellow',
      detail:
        error ||
        'Connecting to this Mac. Waiting for the first complete reading.',
    };
  const age = now - data.at;
  if (!Number.isFinite(age) || age < -5)
    return {
      tone: 'red',
      urgent: true,
      detail:
        'The reading has an invalid time or is ahead of this device’s clock. Check the date and time on this device and the Mac.',
    };
  if (age >= 60)
    return {
      tone: 'red',
      urgent: true,
      detail:
        error ||
        'No fresh dashboard reading for at least a minute. Check that the Mac is awake, BloomGauge is open, and phone access is connected.',
    };
  // A brand-new Mac isn't a problem: it is setting up (the Overview card shows the steps).
  // BloomGauge's own faults above (no fresh reading, clock) still show.
  if (readDarkbloomSetup(data.darkbloomSetup)?.show)
    return {
      tone: 'neutral',
      label: 'Setting up',
      detail:
        'Darkbloom isn’t set up on this Mac yet, so there are no earnings to show. Earnings → My Macs has the steps; each one ticks by itself.',
    };
  const earnings = data.earnings,
    earningsAge = earnings?.updatedAt == null ? null : now - earnings.updatedAt;
  // The backend's own freshness: two polls plus 5 s (45 s at the usual 20 s poll).
  const poll =
    typeof earnings?.pollSeconds === 'number' &&
    Number.isFinite(earnings.pollSeconds) &&
    earnings.pollSeconds > 0
      ? earnings.pollSeconds
      : 20;
  const earningsFresh = 2 * poll + 5,
    earningsAttention = Math.max(300, 15 * poll);
  if (
    earningsAge !== null &&
    (!Number.isFinite(earningsAge) || earningsAge < -5)
  )
    return {
      tone: 'red',
      urgent: true,
      detail:
        'The earnings reading has an invalid time. Check the clocks on this device and the Mac.',
    };
  if (earningsAge !== null && earningsAge >= earningsAttention)
    return {
      tone: 'red',
      urgent: true,
      detail:
        'Earnings have not refreshed for at least five minutes. The balance is last confirmed, not current.',
    };
  if (age > 10)
    return {
      tone: 'yellow',
      detail:
        error ||
        'Waiting for a fresh dashboard reading. Retrying automatically; last confirmed values are retained.',
    };
  if (
    !earnings ||
    earnings.status !== 'ok' ||
    !!earnings.error ||
    earningsAge === null ||
    earningsAge > earningsFresh
  )
    return {
      tone: 'yellow',
      detail:
        'BloomGauge is connected, but earnings are waiting for a fresh confirmed reading.',
    };
  if (readout) return readoutHealth(readout, error);
  if (!data.provider?.online)
    return {
      tone: 'yellow',
      detail:
        'BloomGauge is connected. Darkbloom is stopped or its provider reading is not yet available; see Control → Now if this is unexpected.',
    };
  const steady = steadyPause(data);
  if (steady)
    return {
      tone: 'neutral',
      label: 'Connected',
      detail: `Readings are current. ${steady}`,
    };
  if (
    data.provider.tracking?.counting === false ||
    (data.pulse &&
      ['paused', 'unmatched', 'offline', 'stale'].includes(data.pulse.status))
  )
    return {
      tone: 'yellow',
      detail:
        'BloomGauge is connected. Model readiness or statistics are still updating; model details explain the current run.',
    };
  return {
    tone: 'green',
    detail: error
      ? `A refresh was interrupted; retrying automatically. The last confirmed readings are still recent. ${error}`
      : GREEN_DETAIL,
  };
}

/** Five seconds to show a brief degradation; ten healthy seconds to recover.
 * Sustained outages, severely stale earnings and clock faults are never hidden.
 */
export function advanceBloomStatus(
  previous: BloomStatusState | null,
  health: BloomHealth,
  now: number,
): BloomStatusState {
  const settled = !!previous?.settled || health.tone === 'green';
  if (
    !previous ||
    health.tone === 'neutral' ||
    previous.tone === 'neutral' ||
    previous.tone === 'purple' ||
    health.urgent ||
    health.immediate ||
    health.tone === 'red'
  )
    return { tone: health.tone, candidate: health.tone, since: now, settled };
  const since =
    previous.candidate === health.tone && now >= previous.since
      ? previous.since
      : now;
  // Until the first healthy reading, 'Updating' is just loading: go green at once.
  const delay =
    health.tone === 'green'
      ? previous.settled || previous.tone === 'red'
        ? 10
        : 0
      : previous.tone === 'red'
        ? 0
        : 5;
  return {
    tone:
      previous.tone === health.tone || now - since >= delay
        ? health.tone
        : previous.tone,
    candidate: health.tone,
    since,
    settled,
  };
}

export const bloomStatusLabel: Record<BloomTone, string> = {
  green: 'Live',
  yellow: 'Updating',
  red: 'Attention',
  neutral: 'Paused',
  purple: 'Switching',
};
