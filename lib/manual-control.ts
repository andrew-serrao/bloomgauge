import type { FirstRequestLine } from './optimizer-manager';

export type CacheAuthorization = {
  status: 'ready' | 'required' | 'unknown';
  detail: string;
  checkedAt: number;
};
export type ManualModel = {
  id: string;
  name: string;
  available: boolean;
  reason?: string | null;
  canStart: boolean;
  startReason: string | null;
  canSwitch: boolean;
  switchReason: string | null;
  /** Only BloomGauge's memory estimate holds this switch: "Switch anyway" may send it. */
  memoryShortOnly?: boolean;
  requiresRuntimeVerification: boolean;
  memoryGB?: number | null;
  loadBudget?: { afterUnloadGB: number; requiredGB: number } | null;
  /** Its files are on this Mac (absent from older backends). */
  downloaded?: boolean;
  /** Darkbloom's catalog marks it inactive (absent from older backends). */
  retired?: boolean;
  /**
   * Enrolled in Darkbloom Autopilot, on the Mac: it passes every check but Autopilot's, so
   * "Turn off Autopilot and switch" can pick it (native/manual_selection.py rows).
   */
  afterAutopilot?: boolean;
  /**
   * How soon a switch to it usually gets its first paid request (native/first_request.py):
   * the confirmation's one line. Absent from older backends; null for a pair.
   */
  firstRequest?: FirstRequestLine | null;
  cacheRecovery?: {
    needed: boolean;
    canAttempt: boolean;
    detail: string;
    retryAt: number | null;
    authorization: CacheAuthorization['status'];
  };
};
export type ManualControl = {
  at: number;
  remote?: boolean;
  currentModel?: string | null;
  session: string;
  mode: string;
  models: ManualModel[];
  queuedModel?: string | null;
  /** 'manual' for a pick in these controls; other kinds are BloomGauge's own restores. */
  requestedKind?: string | null;
  switching: boolean;
  switchingModel?: string | null;
  /** Who started the running switch: you, manager, optimizer or bloomgauge (a restore). */
  switchingBy?: string | null;
  switchingSince?: number | null;
  /** This Mac's usual seconds from start to ready for the switching model, when known. */
  switchEstimateSeconds?: number | null;
  /** A pick made under the Manager, switching now: it becomes the pin when it lands. */
  managerPick?: string | null;
  /** Your trial with the Manager off ("Try X for 2 h"): native/manual_selection.manual_trial_view. */
  trial?: ManualTrialView | null;
  /**
   * Why a pick can't be taken right now (update, closing, switch, queued, warmup, command)
   * and the backend's words for it. Absent from older backends.
   */
  busyKind?: string | null;
  busyReason?: string | null;
  requestId?: string | null;
  /** The queued pick waits only on BloomGauge's memory estimate: "Switch anyway" is offered. */
  memoryShort?: boolean;
  /** "Switch anyway" was asked for the queued pick. */
  memoryOverride?: boolean;
  canCancel: boolean;
  status: string;
  detail: string;
  controlError?: string | null;
  providerControl: {
    status: string;
    /** Absent while Darkbloom isn't set up (status 'unavailable'). */
    version?: string;
    model?: string | null;
    detail: string;
    canStart: boolean;
    canStop: boolean;
    canEnableEndpoint: boolean;
    selectionActionSupported?: boolean;
    endpointSetupRequired?: boolean;
    endpoint?: string;
    endpointDetail?: string;
    operationPending?: boolean;
    configurationIssue?: string | null;
    lastResult?: { id: string; status: string; detail: string } | null;
    cacheRecoveryAuthorization?: CacheAuthorization;
  };
  selectionResult?: {
    id: string;
    model: string;
    status: string;
    detail: string;
    at: number;
    kind: 'start' | 'switch';
    /** Your pick couldn't load, so the model that was running is back (detail says why). */
    recovered?: boolean;
  } | null;
  warmup?: { status: string; detail: string; model?: string } | null;
  /** 59: per-model lines and Re-check (native/model_readiness.model_readings). */
  readings?: unknown;
  queue?: {
    ageSeconds?: number | null;
    idleSeconds: number;
    requiredIdleSeconds: number;
    activity: 'busy' | 'idle' | 'unknown';
    fresh: boolean;
    pauseInSeconds?: number | null;
    pausingForSwitch?: boolean;
  } | null;
};
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const string = (v: unknown): v is string => typeof v === 'string';
const number = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const optionalString = (v: unknown) => v == null || string(v);
const optionalNumber = (v: unknown) => v == null || number(v);
const optionalBool = (v: unknown) => v == null || typeof v === 'boolean';
const receipt = (v: unknown) =>
  record(v) && string(v.id) && !!v.id && string(v.status) && string(v.detail);
const cacheAuthorizationStatus = (v: unknown) =>
  ['ready', 'required', 'unknown'].includes(String(v));

/** Your trial with the Manager off, as the Mac reports it (the 3-second control status and the
 * model controls' view both carry it). `startedAt` null: its switch is still under way;
 * `until` null: until you end it. */
export type ManualTrialView = {
  requestId?: string | null;
  model: string;
  from?: string | null;
  hours?: number | null;
  startedAt?: number | null;
  until?: number | null;
  ended?: boolean;
};
export function validManualTrial(v: unknown): v is ManualTrialView {
  return (
    record(v) &&
    string(v.model) &&
    optionalString(v.from) &&
    optionalString(v.requestId) &&
    ['hours', 'startedAt', 'until'].every((k) => optionalNumber(v[k])) &&
    optionalBool(v.ended)
  );
}
export function validManualControl(v: unknown): v is ManualControl {
  if (
    !record(v) ||
    !(v.trial == null || validManualTrial(v.trial)) ||
    !number(v.at) ||
    v.at <= 0 ||
    !string(v.session) ||
    !string(v.mode) ||
    !string(v.status) ||
    !string(v.detail) ||
    typeof v.switching !== 'boolean' ||
    typeof v.canCancel !== 'boolean' ||
    !optionalBool(v.remote) ||
    !optionalBool(v.memoryShort) ||
    !optionalBool(v.memoryOverride) ||
    ![
      'currentModel',
      'queuedModel',
      'requestedKind',
      'switchingModel',
      'switchingBy',
      'managerPick',
      'busyKind',
      'busyReason',
      'requestId',
      'controlError',
    ].every((k) => optionalString(v[k])) ||
    !['switchingSince', 'switchEstimateSeconds'].every((k) =>
      optionalNumber(v[k]),
    ) ||
    !Array.isArray(v.models) ||
    v.models.length > 256 ||
    new Set(v.models.filter(record).map((m) => m.id)).size !== v.models.length
  )
    return false;
  const p = v.providerControl;
  if (
    !record(p) ||
    // Darkbloom not set up: status 'unavailable', a setup detail and no version
    // (native/provider_control.py snapshot).
    !(
      (string(p.version) && !!p.version) ||
      (p.status === 'unavailable' && p.version == null)
    ) ||
    !string(p.status) ||
    !string(p.detail) ||
    !optionalString(p.model) ||
    !['canStart', 'canStop', 'canEnableEndpoint'].every(
      (k) => typeof p[k] === 'boolean',
    ) ||
    ![
      'selectionActionSupported',
      'endpointSetupRequired',
      'operationPending',
    ].every((k) => optionalBool(p[k])) ||
    !['endpoint', 'endpointDetail', 'configurationIssue'].every((k) =>
      optionalString(p[k]),
    ) ||
    (p.lastResult != null && !receipt(p.lastResult))
  )
    return false;
  const auth = p.cacheRecoveryAuthorization;
  if (
    auth != null &&
    (!record(auth) ||
      !cacheAuthorizationStatus(auth.status) ||
      !string(auth.detail) ||
      !number(auth.checkedAt) ||
      auth.checkedAt <= 0)
  )
    return false;
  for (const m of v.models) {
    if (
      !record(m) ||
      !string(m.id) ||
      !m.id ||
      !string(m.name) ||
      typeof m.available !== 'boolean' ||
      !optionalString(m.reason) ||
      !optionalNumber(m.memoryGB) ||
      !(m.downloaded == null || typeof m.downloaded === 'boolean') ||
      !(m.retired == null || typeof m.retired === 'boolean')
    )
      return false;
    // Older backends remain readable, but the new action is never enabled without its contract.
    if (
      p.selectionActionSupported === true &&
      (!['canStart', 'canSwitch', 'requiresRuntimeVerification'].every(
        (k) => typeof m[k] === 'boolean',
      ) ||
        !optionalString(m.startReason) ||
        !optionalString(m.switchReason))
    )
      return false;
    if (
      m.loadBudget != null &&
      (!record(m.loadBudget) ||
        !number(m.loadBudget.afterUnloadGB) ||
        !number(m.loadBudget.requiredGB))
    )
      return false;
    const cache = m.cacheRecovery;
    if (
      cache != null &&
      (!record(cache) ||
        typeof cache.needed !== 'boolean' ||
        typeof cache.canAttempt !== 'boolean' ||
        !string(cache.detail) ||
        !optionalNumber(cache.retryAt) ||
        !cacheAuthorizationStatus(cache.authorization) ||
        (cache.canAttempt &&
          (!cache.needed || cache.authorization !== 'ready')))
    )
      return false;
  }
  const r = v.selectionResult;
  if (
    r != null &&
    (!receipt(r) ||
      !record(r) ||
      !string(r.model) ||
      !r.model ||
      !number(r.at) ||
      !['start', 'switch'].includes(String(r.kind)) ||
      ![
        'queued',
        'working',
        'completed',
        'failed',
        'cancelled',
        'unchanged',
      ].includes(String(r.status)))
  )
    return false;
  const w = v.warmup;
  if (
    w != null &&
    (!record(w) ||
      !string(w.status) ||
      !string(w.detail) ||
      !optionalString(w.model))
  )
    return false;
  const q = v.queue;
  return (
    q == null ||
    (record(q) &&
      number(q.idleSeconds) &&
      q.idleSeconds >= 0 &&
      number(q.requiredIdleSeconds) &&
      q.requiredIdleSeconds > 0 &&
      ['busy', 'idle', 'unknown'].includes(String(q.activity)) &&
      typeof q.fresh === 'boolean' &&
      optionalNumber(q.ageSeconds) &&
      optionalNumber(q.pauseInSeconds) &&
      optionalBool(q.pausingForSwitch))
  );
}

export type ManualRequest =
  | {
      action: 'select';
      requestId: string;
      model: string;
      expectedProvider: string;
      expectedSession: string;
      verifyRuntime: boolean;
      /** With the Manager on: a trial for 1, 2 or 4 h (0: until you end it), not a pin. */
      trialHours?: TrialHours;
      /** "Switch anyway": Darkbloom's own memory check decides (memoryShortOnly rows). */
      memoryOverride?: boolean;
    }
  | { action: 'provider-stop'; requestId: string; expectedProvider: string };
export const manualRequestKey = 'bloom-manual-pending-v1';
export function readManualRequest(raw: string | null): ManualRequest | null {
  try {
    const v: unknown = JSON.parse(raw || 'null');
    if (
      !record(v) ||
      !string(v.requestId) ||
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v.requestId) ||
      !string(v.expectedProvider) ||
      !v.expectedProvider
    )
      return null;
    const keys =
      v.action === 'select'
        ? [
            'action',
            'requestId',
            'model',
            'expectedProvider',
            'expectedSession',
            'verifyRuntime',
            'trialHours',
            'memoryOverride',
          ]
        : ['action', 'requestId', 'expectedProvider'];
    if (Object.keys(v).some((k) => !keys.includes(k))) return null;
    if (v.action === 'provider-stop') return v as ManualRequest;
    return v.action === 'select' &&
      string(v.model) &&
      !!v.model &&
      string(v.expectedSession) &&
      typeof v.verifyRuntime === 'boolean' &&
      (v.trialHours === undefined ||
        TRIAL_HOURS.includes(v.trialHours as TrialHours)) &&
      (v.memoryOverride === undefined || v.memoryOverride === true)
      ? (v as ManualRequest)
      : null;
  } catch {
    return null;
  }
}
export function manualRequest(
  state: ManualControl,
  model: string,
  requestId: string,
  trialHours?: TrialHours,
): ManualRequest {
  return {
    action: 'select',
    requestId,
    model,
    expectedProvider: state.providerControl.version ?? '',
    expectedSession: state.session,
    verifyRuntime: !!state.models.find((m) => m.id === model)
      ?.requiresRuntimeVerification,
    ...(trialHours !== undefined ? { trialHours } : {}),
    ...(() => {
      const row = state.models.find((m) => m.id === model);
      return row?.memoryShortOnly && !row.canSwitch ? { memoryOverride: true } : {};
    })(),
  };
}

/** A trial's length: 1, 2 or 4 hours, or 0 (until you end it). */
export type TrialHours = 0 | 1 | 2 | 4;
export const TRIAL_HOURS: readonly TrialHours[] = [1, 2, 4, 0];
export function trialLabel(hours: TrialHours): string {
  return hours === 0 ? 'until I stop' : `${hours} h`;
}
/** When a trial starting now would end ("at 12:40"), or null for "until I stop". */
export function trialEnds(hours: TrialHours, now = Date.now() / 1000) {
  return hours === 0 ? null : now + hours * 3600;
}

/** Off: the safety net a pick keeps (native/optimizer.py: a pick that can't load again within
 * 10 minutes goes back to the model that was running, and says why). */
export const OFF_SAFETY_NET =
  'If it can’t load, BloomGauge goes back to the model that was running.';

/** The trial's line in the confirmation: what Try does, and when it goes back. */
export function trialText(
  label: string,
  home: string,
  hours: TrialHours,
  now = Date.now() / 1000,
  managed = true,
): string {
  const ends = trialEnds(hours, now);
  const back =
    ends == null
      ? `until you end it, then goes back to ${home}`
      : `for ${hours === 1 ? '1 hour' : `${hours} hours`}, then goes back to ${home} at ${new Date(ends * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
  // With the Manager off the trial is BloomGauge's own: the same switch, then the same switch
  // back (native/optimizer.manual_trial_tick); automatic switching stays off.
  return `Try: ${managed ? 'the Manager' : 'BloomGauge'} runs ${label} and keeps it running ${back}. If it can’t load, it goes back sooner and says why.`;
}
/** "1 h 20 m", "45 m" or "under a minute": how long until a trial goes back. */
export function trialCountdown(until: number, now = Date.now() / 1000): string {
  if (until - now < 60) return 'under a minute';
  const minutes = Math.ceil((until - now) / 60);
  const h = Math.floor(minutes / 60),
    m = minutes % 60;
  return h ? (m ? `${h} h ${m} m` : `${h} h`) : `${m} m`;
}
/** The countdown line on Control → Now for your trial with the Manager off ("Trying Qwen 3.8 ·
 * back to Gemma in 1 h 20 m"), or null: no trial, or the serving model is no longer its. */
export function manualTrialBanner(
  trial: ManualTrialView | null | undefined,
  current: string | null | undefined,
  label: (id: string) => string = (id) => id,
  now = Date.now() / 1000,
): { title: string; target: string; ending: boolean } | null {
  if (!trial) return null;
  const started = trial.startedAt != null;
  if (started && current && current !== trial.model) return null;
  const home = trial.from ? label(trial.from) : 'the model that was running';
  const name = label(trial.model);
  const title = trial.ended
    ? `Ending the trial of ${name} · back to ${home} once the current job finishes`
    : !started
      ? `Switching to ${name} for a trial · back to ${home} ${trial.hours ? `after ${trial.hours} h` : 'when you end it'}`
      : trial.until != null
        ? `Trying ${name} · back to ${home} in ${trialCountdown(trial.until, now)}`
        : `Trying ${name} until you end it · back to ${home} when you do`;
  return { title, target: trial.model, ending: !!trial.ended };
}
/** What a pick does to automatic control, in the model controls' words (their confirmation,
 * and "Try it" on Why not earning?): with the Manager on, the pick becomes the model it holds
 * (manager.manual_queued), a lasting change until the owner chooses Manager on again (the
 * release in Optimizer's mode picker); otherwise automatic switching stays off
 * (manual_selection). */
export function manualPickEffect(label: string, managed: boolean): string {
  return managed
    ? `The Manager keeps ${label} running and won’t switch away from it until you choose Manager again.`
    : 'Automatic switching stays off.';
}
/** The model controls' confirmation text for a pick: Start, Switch, Prepare, Keep or Pin. */
export function manualConsequence({
  label,
  current,
  fit,
  stopped,
  sameRunning,
  setup,
  managed,
}: {
  label: string;
  /** The running model's name ("instead of …"), or ''. */
  current: string;
  /** The memory check in a few words, or ''. */
  fit: string;
  stopped: boolean;
  /** The pick is the model already running. */
  sameRunning: boolean;
  /** Pre-warming still needs its one-time setup (endpointSetupRequired). */
  setup: boolean;
  /** The Manager is on: the pick becomes its pin. */
  managed: boolean;
}): string {
  return stopped
    ? `Starts Darkbloom with ${label} and checks that it is loaded.${fit ? ` ${fit}.` : ''}`
    : sameRunning && !setup
      ? managed
        ? `Nothing restarts. The Manager keeps ${label} running, restores it if it fails and won’t switch away from it until you choose Manager again.`
        : `Nothing restarts. Automatic switching turns off and ${label} keeps serving.`
      : sameRunning
        ? `Sets up pre-warming for ${label}. Darkbloom restarts once and accepted requests finish first.`
        : `Darkbloom restarts with ${label}${current ? ` instead of ${current}` : ''}; with Darkbloom 0.9.9 or later, accepted requests finish first.${fit ? ` ${fit}.` : ''} ${manualPickEffect(label, managed)}`;
}
export function manualRequestObserved(
  state: ManualControl,
  request: ManualRequest,
): boolean {
  if (request.action === 'provider-stop')
    return state.providerControl.lastResult?.id === request.requestId;
  return (
    state.selectionResult?.id === request.requestId &&
    state.selectionResult.model === request.model
  );
}
export function manualControlFresh(
  state: ManualControl | null,
  now = Date.now() / 1000,
): boolean {
  return !!state && now - state.at < 15 && now - state.at >= -5;
}
export function currentManualWarmup(state: ManualControl | null) {
  return state?.providerControl.status === 'running' &&
    !state.switching &&
    !state.providerControl.operationPending &&
    state.warmup?.model &&
    state.warmup.model === state.currentModel
    ? state.warmup
    : undefined;
}
export function manualBlocker(
  state: ManualControl | null,
  model: string,
  now = Date.now() / 1000,
): string | null {
  if (!manualControlFresh(state, now))
    return 'Waiting for fresh model status. Retrying automatically.';
  if (!state!.providerControl.selectionActionSupported)
    return 'These model controls need the updated BloomGauge app on this Mac.';
  const p = state!.providerControl,
    target = state!.models.find((m) => m.id === model);
  if (
    p.operationPending ||
    state!.queuedModel ||
    state!.switching ||
    (state!.selectionResult &&
      ['queued', 'working'].includes(state!.selectionResult.status))
  )
    return (
      state!.busyReason || 'Waiting for the current model command to finish.'
    );
  // A pre-warm check or a Darkbloom command still running: the backend says which.
  if (state!.busyReason) return state!.busyReason;
  if (p.status === 'unavailable' && p.detail) return p.detail;
  if (!['stopped', 'running'].includes(p.status))
    return 'Checking whether Darkbloom is running. Your selection is saved here.';
  if (!target) return 'Choose a downloaded model to continue.';
  const stopped = p.status === 'stopped';
  if (
    stopped &&
    target.cacheRecovery?.needed &&
    target.canStart &&
    (!target.cacheRecovery.canAttempt ||
      target.cacheRecovery.authorization !== 'ready' ||
      p.cacheRecoveryAuthorization?.status !== 'ready' ||
      now - p.cacheRecoveryAuthorization.checkedAt > 45 ||
      now - p.cacheRecoveryAuthorization.checkedAt < -5)
  )
    return 'Checking cache cleanup permission before starting this model. Refresh status to check again.';
  if (!(stopped ? target.canStart : target.canSwitch))
    return (
      (stopped ? target.startReason : target.switchReason) ||
      'This model is unavailable on this Mac right now.'
    );
  // The running model with Manual on is not a blocker: the button reads "Already running"
  // and is disabled (nothingToDo); a line saying so again looked like an error (Oct 6).
  return null;
}

/**
 * A refused model or optimizer command, from its reply. `busy`: refused only because another
 * model change is running (409, code 'busy'). That is expected, the page says what to wait
 * for, and it is not a problem to report. Other refusals keep the backend's words.
 */
export function readRefusal(
  status: number,
  body: unknown,
  fallback: string,
): { message: string; busy: boolean } {
  const error =
    record(body) && string(body.error) && body.error.trim()
      ? body.error.trim()
      : fallback;
  const busy = status === 409 && record(body) && body.code === 'busy';
  return { message: error, busy };
}

/** A failed or cancelled pick's card says the switch "never started" (Oct 21: a long request
 * outlasted Darkbloom's wait). Once that same model is the one serving, because Darkbloom
 * restarted or the Manager restored it, the card is no longer true, so it goes. A pick that
 * went back to the old model keeps its card (`recovered`). */
export function pickResultStillTrue<
  T extends { status: string; model: string; recovered?: boolean },
>(result: T | null, serving: string[]): result is T {
  if (!result || !['failed', 'cancelled'].includes(result.status)) return false;
  return !!result.recovered || !serving.includes(result.model);
}

/** Pre-warming's one-time setup as the Mac says it: the backend's own sentence for this points
 * at the page you are on, so on the Mac this one replaces it. */
export const PREWARM_SETUP_TEXT =
  'Pre-warming is set up the next time you choose a model and Confirm.';

/**
 * What "Model & service details" says about pre-warming and Darkbloom's setup, each fact once.
 * The fold used to print the setup sentence, the backend's own words for it and the control
 * error that repeats them: three lines for one thing (Oct 24 audit, L-1). From a phone the
 * backend's words stay, since they name the Mac.
 */
export function serviceNotes(
  state: ManualControl | null | undefined,
  stopped: boolean,
): string[] {
  const provider = state?.providerControl;
  if (!provider) return [];
  const notes: string[] = [];
  const add = (text: string | null | undefined) => {
    const line = (text ?? '').trim();
    if (line && !notes.includes(line)) notes.push(line);
  };
  if (provider.endpointSetupRequired) {
    add(
      state?.remote
        ? provider.endpointDetail || PREWARM_SETUP_TEXT
        : PREWARM_SETUP_TEXT,
    );
  } else if (!stopped && provider.endpoint !== 'ready') {
    add(provider.endpointDetail || 'Pre-warming not ready yet');
  }
  add(provider.configurationIssue);
  // The control error repeats the endpoint's words while pre-warming isn't ready.
  if (
    state?.controlError &&
    provider.status === 'running' &&
    state.controlError.trim() !== (provider.endpointDetail ?? '').trim()
  ) {
    add(state.controlError);
  }
  return notes;
}
