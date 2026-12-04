export type RunSession = {
  id: number;
  status: string;
  models: string[];
  startedAt: number;
};
export type MultiModelReporting = {
  at: number;
  sessionId: number | null;
  models: string[];
  managedBy: 'darkbloom';
  counting: boolean;
  detail: string;
  automationSupported: false;
  /** Offered models no longer downloaded here (`darkbloom models remove`): Darkbloom
   * keeps offering them until it restarts. Empty when none or not yet known. */
  offeredNotDownloaded?: string[];
  /** Darkbloom Autopilot (native/autopilot_view.py): an enrolled Mac offers every download. */
  autopilot?: { enrolled: boolean; phase: string | null };
};
/** The switch readout's kind for the Pulse (1.61 G3): it answers "is a model ready?" in
 * place of the busy flag and the warm-up status. A plain shape, so this file stays free of
 * imports (native/test_pulse_run_status.mjs loads it as it is). */
export type PulseReadout = { kind: string; detail?: string };
export type PulseRunStatus = {
  label: string;
  tone: 'normal' | 'notice';
  detail: string;
  progress?: string;
  reason?: string;
};
const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};
const str = (v: unknown) => (typeof v === 'string' ? v : '');
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const sameModels = (a: unknown, b: string[]) =>
  Array.isArray(a) &&
  a.length === b.length &&
  new Set(a).size === a.length &&
  a.every((v) => typeof v === 'string' && b.includes(v));

// The Pulse's reason line for an enrolled Mac (lib/autopilot.ts has the card's full words).
const AUTOPILOT_LEFT =
  ' BloomGauge’s Manager steps back while you’re enrolled. To pick a model yourself, turn off Autopilot first.';
const AUTOPILOT_REASON: Record<string, string> = {
  shadow:
    'Darkbloom’s Autopilot trial watches only: Darkbloom offers every downloaded model and records what it would change; nothing moves yet.' +
    AUTOPILOT_LEFT,
  waiting:
    'Enrolled in Darkbloom Autopilot; waiting for Darkbloom to start it.' +
    AUTOPILOT_LEFT,
  active:
    'Darkbloom Autopilot manages which of your models are loaded.' +
    AUTOPILOT_LEFT,
  transitioning: 'Darkbloom Autopilot is changing models.' + AUTOPILOT_LEFT,
  recovering:
    'Darkbloom is finishing a model change it started.' + AUTOPILOT_LEFT,
  paused: 'Autopilot is paused: models stay as they are.' + AUTOPILOT_LEFT,
};

const READOUT_RUN: Record<string, [string, string] | undefined> = {
  switching: ['Switching model', 'A model switch is running.'],
  restoring: ['Restoring model', 'Going back to the earlier model.'],
  failed: ['Not ready', 'The model did not load.'],
  notready: ['Not ready', 'No model is ready to earn yet.'],
  checking: ['Checking', 'Waiting for fresh model readings.'],
};
function readoutRun(readout: PulseReadout): PulseRunStatus | null {
  const words = READOUT_RUN[readout.kind];
  return words
    ? { label: words[0], tone: 'notice', detail: readout.detail || words[1] }
    : null;
}

/** Describe the executed run, never an unexecuted opportunity. Trial fields from builds
 * before 58 (demandAuto.trial, spikeReview, paidAlternative) are ignored. */
export function pulseRunStatus(
  value: unknown,
  session: RunSession | null | undefined,
  now: number,
  reporting?: unknown,
  readout?: PulseReadout | null,
): PulseRunStatus {
  const d = obj(value);
  const unknown: PulseRunStatus = {
    label: 'Run status unavailable',
    tone: 'notice',
    // One state word, no paragraph (TRIM-UI; beta 55 review).
    detail: 'Waiting',
  };
  // Reporting remains usable without an optimizer plan, subscription or API
  // response. Its proof must belong to the exact fresh collection session.
  const report = obj(reporting ?? d.reporting);
  if (
    session?.status === 'active' &&
    session.models.length > 2 &&
    finite(report.at) &&
    now - report.at < 15 &&
    now - report.at > -5 &&
    report.at >= session.startedAt &&
    report.sessionId === session.id &&
    sameModels(report.models, session.models) &&
    new Set(session.models).size === session.models.length &&
    report.managedBy === 'darkbloom' &&
    report.automationSupported === false &&
    typeof report.counting === 'boolean' &&
    typeof report.detail === 'string'
  ) {
    const autopilot = obj(report.autopilot);
    const enrolled = autopilot.enrolled === true;
    return {
      label: `${session.models.length}-model monitoring${report.counting ? '' : ' paused'}`,
      tone: report.counting ? 'normal' : 'notice',
      progress: enrolled
        ? autopilot.phase === 'shadow'
          ? 'Darkbloom Autopilot trial'
          : 'Darkbloom Autopilot'
        : 'Managed by Darkbloom',
      detail: report.detail,
      // While enrolled, never suggest picking a model (0.9.16 would rewrite the enrolled set).
      reason: enrolled
        ? (AUTOPILOT_REASON[str(autopilot.phase)] ?? AUTOPILOT_REASON.waiting)
        : 'Darkbloom manages this model set; BloomGauge reports on it and never changes it. The Manager runs one model, or a pair without Gemma. To use it, pick one model in Model controls, then turn the Manager on.',
    };
  }
  // 1.61 G3: while a fresh readout says a model is switching, not ready or being checked,
  // that is the label: the same words as the header light and the Control card.
  const said = readout ? readoutRun(readout) : null;
  if (said) return said;
  if (!finite(d.at) || now - d.at > 45 || now - d.at < -5) return unknown;
  const detail = str(d.detail);
  if (!readout && (d.busy === true || str(d.requestedModel))) {
    const recovery = /recovery|restore/.test(str(d.requestedKind));
    return {
      label: recovery
        ? 'Restoring model'
        : d.busy
          ? 'Switching model'
          : 'Switch queued',
      tone: 'notice',
      detail,
    };
  }
  if (!session || session.status !== 'active')
    return {
      label: 'No active run',
      tone: 'notice',
      detail: 'The provider session has ended or is not yet available.',
    };
  if (
    !sameModels(d.currentModels, session.models) ||
    d.at < session.startedAt
  ) {
    return {
      label: 'Updating run status',
      tone: 'notice',
      detail: 'Matching the Manager to this provider session.',
    };
  }
  const warm = obj(d.warmup);
  if (!readout && warm.status && warm.status !== 'ready')
    return {
      label: 'Model warming / not ready',
      tone: 'notice',
      detail: str(warm.detail) || detail,
    };
  if (d.mode === 'observe')
    return {
      label: 'Automatic control off',
      tone: 'notice',
      detail:
        'BloomGauge isn’t choosing models. This model keeps serving while BloomGauge records passive history.',
    };
  return {
    label: 'Normal run',
    tone: 'normal',
    detail:
      detail ||
      'Serving the selected model and passively recording its results.',
  };
}
