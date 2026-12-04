// Type only (erased): tests import this module without a resolver for extensionless TS.
import type { ManualTrialView } from './manual-control';

export type OptimizerControlState = {
  at: number;
  controlVersion: string;
  providerVersion?: string | null;
  currentModel?: string | null;
  actualMode: string;
  lastRequestId?: string | null;
  operation?: { id: string; status: string; detail: string } | null;
  providerRunning: boolean;
  hasSavedPlan: boolean;
  firstPlan: boolean;
  selected: string[];
  demandPolicy: Record<string, number>;
  models: {
    id: string;
    name: string;
    available: boolean;
    reason?: string | null;
    selected?: boolean;
  }[];
  automatic: {
    mode: 'on' | 'manual';
    phase: 'manual' | 'starting' | 'waiting' | 'active' | 'blocked';
    detail: string;
    intentId?: string;
    /** The person's own turn-on failed in the last 30 minutes (native/optimizer_control.py).
     * Phase 'blocked' alone can also be a live problem (a catalog that won't read). */
    failedOn?: boolean;
    canEnable: boolean;
    blocker?: {
      code: string;
      action: 'retry' | 'configure' | 'manual' | 'controller' | 'upgrade';
    };
    /** The Manager takes over from a selection it can't hold (a Gemma pair, 3+ models):
     * On starts `target` (native/optimizer_control.py projection, beta 59). */
    takeover?: Takeover | null;
  };
  warmup?: { status?: string; detail?: string };
  /** Compact manager status (lib/optimizer-manager.ts readManagerSummary). */
  manager?: Record<string, unknown> | null;
  /** Your trial with the Manager off ("Try X for 2 h"): the countdown on Now. */
  manualTrial?: ManualTrialView | null;
  /** The effective strategy (native/optimizer_control.py): always 'manager' from beta 58.
   * Older backends could say 'legacy'; it is accepted and not read. */
  strategy?: 'manager' | 'legacy' | null;
};

export type Takeover = { target: string; label: string; detail: string };

const takeoverShape = (t: unknown): t is Takeover =>
  record(t) &&
  typeof t.target === 'string' &&
  !!t.target &&
  typeof t.label === 'string' &&
  typeof t.detail === 'string';

/** The Manager button's sub-line while the Manager takes over ("Switching to Gemma 4 26B
 * alone…", the Manager's words): from On being turned on until the target serves. */
export function takeoverLine(state: OptimizerControlState | null): string | null {
  if (!state) return null;
  const turning = state.automatic.takeover;
  if (state.automatic.mode === 'on' && turning?.detail) return turning.detail;
  const running = state.manager?.takeover;
  if (
    state.automatic.mode === 'on' &&
    record(running) &&
    typeof running.detail === 'string' &&
    running.detail
  )
    return running.detail;
  return null;
}

/** A turn-on the person asked for that failed (the server stops saying so after 30 minutes):
 * what the Control tab lands on, with the reason and one retry. Not any 'blocked' phase: a live
 * problem (a model catalog that won't read) reads 'blocked' too and is not a failed turn-on. */
export function failedTurnOn(state: OptimizerControlState | null): boolean {
  return (
    !!state &&
    state.automatic.mode === 'manual' &&
    state.automatic.phase === 'blocked' &&
    state.automatic.failedOn === true
  );
}

export function validOptimizerControl(
  value: unknown,
): value is OptimizerControlState {
  if (!record(value)) return false;
  const v = value as OptimizerControlState;
  const a = v.automatic;
  return (
    Number.isFinite(v.at) &&
    v.at > 0 &&
    typeof v.controlVersion === 'string' &&
    !!v.controlVersion &&
    (v.providerVersion == null || typeof v.providerVersion === 'string') &&
    (v.currentModel == null || typeof v.currentModel === 'string') &&
    typeof v.actualMode === 'string' &&
    record(v.demandPolicy) &&
    (v.lastRequestId == null || typeof v.lastRequestId === 'string') &&
    (v.operation == null ||
      (record(v.operation) &&
        typeof v.operation.id === 'string' &&
        !!v.operation.id &&
        [
          'pending',
          'starting',
          'waiting',
          'active',
          'blocked',
          'cancelled',
        ].includes(v.operation.status) &&
        typeof v.operation.detail === 'string')) &&
    Object.values(v.demandPolicy).every(
      (n) => typeof n === 'number' && Number.isFinite(n),
    ) &&
    typeof v.providerRunning === 'boolean' &&
    typeof v.hasSavedPlan === 'boolean' &&
    typeof v.firstPlan === 'boolean' &&
    modelIds(v.selected, 256) &&
    Array.isArray(v.models) &&
    v.models.length <= 256 &&
    v.models.every(
      (m) =>
        record(m) &&
        typeof m.id === 'string' &&
        !!m.id &&
        typeof m.name === 'string' &&
        typeof m.available === 'boolean' &&
        (m.reason == null || typeof m.reason === 'string') &&
        (m.selected == null || typeof m.selected === 'boolean'),
    ) &&
    record(a) &&
    ['on', 'manual'].includes(a.mode) &&
    ['manual', 'starting', 'waiting', 'active', 'blocked'].includes(a.phase) &&
    typeof a.detail === 'string' &&
    typeof a.canEnable === 'boolean' &&
    (a.blocker == null ||
      (record(a.blocker) &&
        typeof a.blocker.code === 'string' &&
        ['retry', 'configure', 'manual', 'controller', 'upgrade'].includes(
          a.blocker.action,
        ))) &&
    (a.intentId == null || typeof a.intentId === 'string') &&
    (a.failedOn == null || typeof a.failedOn === 'boolean') &&
    (a.takeover == null || takeoverShape(a.takeover)) &&
    (v.warmup == null ||
      (record(v.warmup) &&
        (v.warmup.status == null || typeof v.warmup.status === 'string') &&
        (v.warmup.detail == null ||
          typeof v.warmup.detail === 'string'))) &&
    // Read field by field later (readManagerSummary): only its shape is checked here.
    (v.manager == null || record(v.manager)) &&
    (v.manualTrial == null || manualTrialShape(v.manualTrial)) &&
    (v.strategy == null || v.strategy === 'manager' || v.strategy === 'legacy')
  );
}

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
/** The shape lib/manual-control validManualTrial checks (kept here: no runtime import). */
const manualTrialShape = (v: unknown): v is ManualTrialView =>
  record(v) &&
  typeof v.model === 'string' &&
  (v.from == null || typeof v.from === 'string') &&
  (v.requestId == null || typeof v.requestId === 'string') &&
  ['hours', 'startedAt', 'until'].every(
    (k) => v[k] == null || (typeof v[k] === 'number' && Number.isFinite(v[k])),
  ) &&
  (v.ended == null || typeof v.ended === 'boolean');
const modelIds = (value: unknown, limit: number): value is string[] =>
  Array.isArray(value) &&
  value.length <= limit &&
  value.every((id) => typeof id === 'string' && !!id) &&
  new Set(value).size === value.length;

export type AutomaticRequest = {
  action: 'set-automatic';
  enabled: boolean;
  requestId: string;
  expectedControl: string;
  expectedProvider?: string;
  models?: string[];
  demandPolicy?: Record<string, number>;
};
export const automaticRequestKey = 'bloom-optimizer-pending-v1';

/** Manager: release the pinned model; the manager chooses the home model again. */
export type ReleasePinRequest = {
  action: 'release-pin';
  requestId: string;
  expectedControl: string;
};
export function releasePinRequest(
  state: OptimizerControlState,
  requestId: string,
): ReleasePinRequest {
  return {
    action: 'release-pin',
    requestId,
    expectedControl: state.controlVersion,
  };
}

/** Manager: run Recommended (on) or today's home model again (off). Turning it on moves
 * nothing; the Manager moves once another model is recommended for 15 min (native/recommend.py). */
export type FollowRecommendedRequest = {
  action: 'follow-recommended';
  requestId: string;
  expectedControl: string;
  on: boolean;
};
export function followRecommendedRequest(
  state: OptimizerControlState,
  on: boolean,
  requestId: string,
): FollowRecommendedRequest {
  return {
    action: 'follow-recommended',
    requestId,
    expectedControl: state.controlVersion,
    on,
  };
}

export function initialOptimizerModels(state: OptimizerControlState): string[] {
  // The stopped/warming current model remains part of the reviewed first plan.
  // Its runtime eligibility is checked by the guarded backend before enabling.
  // A selection saved from the plan settings wins over "every available model".
  const available = state.models.filter((m) => m.available).map((m) => m.id);
  const saved = state.selected.filter((id) => available.includes(id));
  return [
    ...new Set([state.currentModel, ...(saved.length ? saved : available)]),
  ]
    .filter((id): id is string => !!id)
    .slice(0, 16);
}

export function automaticRequest(
  state: OptimizerControlState,
  enabled: boolean,
  requestId: string,
): AutomaticRequest {
  return {
    action: 'set-automatic',
    enabled,
    requestId,
    expectedControl: state.controlVersion,
    ...(enabled && state.providerVersion
      ? { expectedProvider: state.providerVersion }
      : {}),
    ...(enabled && state.firstPlan
      ? {
          models: initialOptimizerModels(state),
          demandPolicy: { ...state.demandPolicy },
        }
      : {}),
  };
}

export function readAutomaticRequest(
  raw: string | null,
): AutomaticRequest | null {
  try {
    const v: unknown = JSON.parse(raw || 'null');
    if (
      !record(v) ||
      v.action !== 'set-automatic' ||
      typeof v.enabled !== 'boolean' ||
      typeof v.requestId !== 'string' ||
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v.requestId) ||
      typeof v.expectedControl !== 'string' ||
      !v.expectedControl ||
      Object.keys(v).some(
        (k) =>
          ![
            'action',
            'enabled',
            'requestId',
            'expectedControl',
            'expectedProvider',
            'models',
            'demandPolicy',
          ].includes(k),
      ) ||
      (v.expectedProvider !== undefined &&
        typeof v.expectedProvider !== 'string') ||
      // The Manager can hold one model.
      (v.models !== undefined &&
        (!modelIds(v.models, 16) || v.models.length < 1)) ||
      (v.demandPolicy !== undefined &&
        (!record(v.demandPolicy) ||
          !Object.values(v.demandPolicy).every(
            (n) => typeof n === 'number' && Number.isFinite(n),
          ))) ||
      (!v.enabled &&
        ['expectedProvider', 'models', 'demandPolicy'].some((k) => k in v))
    )
      return null;
    return v as AutomaticRequest;
  } catch {
    return null;
  }
}

export function optimizerRequestObserved(
  state: OptimizerControlState,
  request: AutomaticRequest,
): boolean {
  return (
    state.lastRequestId === request.requestId ||
    state.automatic.intentId === request.requestId ||
    state.operation?.id === request.requestId
  );
}

export function optimizerControlFresh(
  state: OptimizerControlState | null,
  now = Date.now() / 1000,
): boolean {
  return !!state && now - state.at < 15 && now - state.at >= -5;
}

export function optimizerPhaseLabel(state: OptimizerControlState): string {
  if (state.automatic.phase === 'starting') return 'Preparing to start';
  if (state.automatic.phase === 'waiting') return 'Getting ready';
  if (state.automatic.phase === 'blocked')
    return state.providerRunning
      ? 'Needs attention'
      : 'Manager could not start';
  if (state.automatic.phase === 'active') return 'Manager on';
  return state.providerRunning ? 'Manual · model running' : 'Darkbloom stopped';
}

/** Manager: "End now" on your trial; the Manager goes back to the home model. */
export type EndTrialRequest = { action: 'end-trial'; requestId: string };
export function endTrialRequest(requestId: string): EndTrialRequest {
  return { action: 'end-trial', requestId };
}

/** Manager: "Go back now" on a trip your switch rule started (and any excursion the backend
 * allows to end this way); that rule then waits 60 minutes before it can switch again. */
export type EndExcursionRequest = {
  action: 'end-excursion';
  requestId: string;
};
export function endExcursionRequest(requestId: string): EndExcursionRequest {
  return { action: 'end-excursion', requestId };
}

/**
 * On is being turned on: an On request (operation) is still pending, starting or waiting.
 * Not the Manager's own "waiting" phase: an On Manager that holds (stepped back for Darkbloom
 * Autopilot, waiting for a pick after Autopilot was turned off, recovering) reads phase
 * 'waiting' too, and a pick is exactly what it may be waiting for (Oct 2, Andrew's Mac).
 */
export function turningOn(state: OptimizerControlState | null): boolean {
  return ['pending', 'starting', 'waiting'].includes(
    state?.operation?.status ?? '',
  );
}
