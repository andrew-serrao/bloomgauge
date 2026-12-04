'use client';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  CircleCheck,
  LoaderCircle,
  MapPin,
  Plane,
  ShieldCheck,
} from 'lucide-react';
import {
  ResponseValidationError,
  startChartPolling,
} from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { readStatusJSON } from '@/lib/connection-status';
import {
  validOptimizerControl,
  optimizerPhaseLabel,
  optimizerControlFresh,
  initialOptimizerModels,
  automaticRequest,
  automaticRequestKey,
  readAutomaticRequest,
  optimizerRequestObserved,
  followRecommendedRequest,
  releasePinRequest,
  endTrialRequest,
  endExcursionRequest,
  takeoverLine,
  failedTurnOn,
  turningOn as onPending,
  type AutomaticRequest,
  type OptimizerControlState,
} from '@/lib/optimizer-control';
import {
  actionFailure,
  recordActionFailure,
  type ActionReply,
} from '@/lib/support-issues';
import {
  manualTrialBanner,
  readRefusal,
  validManualControl,
  type ManualControl,
} from '@/lib/manual-control';
import {
  HELD_SOURCES,
  confirmBarLine,
  confirmText,
  managerConfirmBody,
  manualConfirmBody,
  pairQuestion,
  startPreview,
  thenUnavailable,
  type Applied,
  type Mode59,
  type Preview,
} from '@/lib/mode-confirm';
import { setMemory } from '@/lib/manual-set-memory';
import {
  AUTOPILOT_SHADOW_NOTICE,
  autopilotRefusal,
  keepRefusal,
  managerRefusal,
  refusalKept,
  joinProblem,
  joiningCommand,
  type AutopilotRefusal,
  wayBackLine,
} from '@/lib/autopilot';
import { AutopilotRefusalNotice } from './autopilot-card';
import {
  readiness as readinessOf,
  readManagerSummary,
  withSummary,
  withoutCircularHint,
  trialBanner,
  ruleBanner,
  rulesModeText,
  type ManagerView,
} from '@/lib/optimizer-manager';
import { ManagerStatusCard } from './manager-status';
import { Button } from '@/components/ui/button';
import { useScreenActive } from './app-navigation';
import { StdCard, StdRows } from './std-rows';
import { shortModel } from './shared';
import { rememberModelNames } from '@/lib/model-label';
import { macStateFromPace } from '@/lib/glossary';
import { ManualModelControl } from './manual-model';
import { ManualModelsMenu, servingSet } from './manual-models-menu';
import { ConfirmBar, ManagerChoices } from './mode-confirm-bar';
import { SetupStepsLink, useSetupCardOnScreen } from './darkbloom-setup';
import './control-now.css';

/** The Autopilot mode's one line (Andrew, Oct 9): what BloomGauge keeps doing (the button's
 * "Darkbloom manages" already says what Darkbloom does). */
export const AUTOPILOT_MODE_LINE =
  'BloomGauge still keeps Darkbloom running and tells you if the Mac goes offline.';
import {
  AutopilotSetting,
  cancelAutopilotJoin,
  joinAutopilot,
  refreshAutopilot,
  TurnOff,
  useAutopilotView,
} from './autopilot-card';
import { JoinProblem, JoinProgress } from './autopilot-join';
import { OptimizerIntro } from './optimizer-intro';
import { countFeature } from '@/lib/feature-counts';
import { introSeenKey } from '@/lib/optimizer-intro';
import type { OptimizerConfirmation } from '@/lib/optimizer-live';

export function OptimizerControl({
  onSettings,
  onChanged,
  connectionError = '',
  plan,
  manager: managerView = null,
  confirmation = null,
  lastPause = null,
  nowRate = null,
  recentPaidJobs = null,
  serving = null,
  at,
  onOpenRules,
  more = null,
}: {
  /** This Mac's Now ¢/h (30 min; null: no live reading), for Serving vs Idle. */
  nowRate?: number | null;
  /** This Mac's paid jobs in the last 10 min (its own summary; null: unknown): decides
   * Serving vs Idle when known (lib/glossary macStateFromPace). */
  recentPaidJobs?: number | null;
  /** provider.servingNow and its clock, for the Now row's working word (manual-model.tsx). */
  serving?: unknown;
  at?: number;
  onSettings: () => void;
  /** Opens Manager Switching Rules from the Manager card's Switching row. */
  onOpenRules?: () => void;
  onChanged: () => void;
  connectionError?: string;
  /** The Manager's plan, edited in place on this card. */
  plan?: ReactNode;
  /** The pay check before a Manager move (demandAuto.confirmation), for its progress bar. */
  confirmation?: OptimizerConfirmation | null;
  /** The manager's view from GET /api/optimizer (refreshed every 30 s). */
  manager?: ManagerView | null;
  /** Why automatic control is off, when it paused itself. */
  lastPause?: { at: number; model: string | null; detail: string } | null;
  /** The Models card's lines from the tab, when they apply (Models held at once, the models
   * Darkbloom offers): above Model & service details. */
  more?: ReactNode;
}) {
  const visible = usePageVisible(),
    active = useScreenActive();
  const [state, setState] = useState<OptimizerControlState | null>(null);
  // Beta 59 (Andrew, Oct 8–10): Manual · Manager · Autopilot. Tapping a mode only PREVIEWS it
  // (page state: nothing is sent, saved, paused or cancelled; reads only); one Confirm applies
  // the mode with its models and options (native/mode_confirm.py). The dev server's ?mode59=
  // shows one for screenshots.
  const [preview, setPreview] = useState<Preview | null>(null);
  const [devView] = useState<Mode59 | null>(
    () =>
      (import.meta.env.DEV
        ? (new URLSearchParams(location.search).get('mode59') as Mode59 | null)
        : null) ?? null,
  );
  // GET /api/model-control: the models, what serves and the session Confirm binds to.
  const [manualState, setManualState] = useState<ManualControl | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false),
    [confirmError, setConfirmError] = useState('');
  // A lost reply: Confirm again sends the same request ID (answered, never sent twice).
  const confirmRetry = useRef<{ key: string; id: string } | null>(null);
  const [autopilotView, setAutopilotView] = useAutopilotView(active);
  // Join (Oct 24): Darkbloom works for minutes. The Confirm bar becomes a progress bar, the
  // result says why not, and the chips show it (autopilot-join.tsx). `dismissedJoin`: the
  // problem the person closed (by its command id).
  const joining = joiningCommand(autopilotView);
  const problem = joinProblem(autopilotView);
  const [dismissedJoin, setDismissedJoin] = useState('');
  // The failed turn-on (its intent id) the person closed with Manual or Cancel: an old failure
  // doesn't pull the page back to the Manager view once they chose.
  const [dismissedBlock, setDismissedBlock] = useState('');
  useEffect(() => {
    if (joining) setPreview(null); // the preview was the Confirm; it has been sent
  }, [joining]);
  // Overview's setup card (getting-ready.tsx): while it shows, Darkbloom isn't set up yet.
  const setupCard = useSetupCardOnScreen();
  // The 3-second control status carries the manager's live facts; the full view
  // (every 30 s) adds evidence and the ledger.
  const summary = optimizerControlFresh(state)
    ? readManagerSummary(state?.manager)
    : null;
  const manager = withSummary(managerView, summary);
  const [loadError, setLoadError] = useState(''),
    [actionError, setActionError] = useState('');
  // Refused because of Darkbloom Autopilot (nothing sent): a banner with the choice.
  const [refusal, setRefusal] = useState<AutopilotRefusal | null>(null);
  const [, setKept] = useState(0); // "Keep Autopilot" re-renders without the banner
  const [sending, setSending] = useState(false),
    [revision, setRevision] = useState(0);
  const [uncertain, setUncertain] = useState(false);
  // The first-plan intro (Turn the Manager on / Not now).
  const [intro, setIntro] = useState(false);
  // Two or more ticked models: Confirm asks before it starts them together (lib/mode-confirm
  // pairQuestion). Any change to the preview drops the question.
  const [pairAsk, setPairAsk] = useState<{ title: string; detail: string } | null>(null);
  useEffect(() => setPairAsk(null), [preview]);
  // "End trip" on a trip your switch rule started: asks first (the rule then waits an hour).
  const [ruleConfirm, setRuleConfirm] = useState(false);
  const pending = useRef(false),
    epoch = useRef(0);
  const lastReading = useRef(0);
  // Store the entire request: a UUID retry must have identical content, even if
  // the model catalog or plan changes while the reply is missing.
  const retry = useRef<AutomaticRequest | null>(null);
  function remember(request: AutomaticRequest | null) {
    retry.current = request;
    setUncertain(!!request);
    try {
      if (request)
        localStorage.setItem(automaticRequestKey, JSON.stringify(request));
      else localStorage.removeItem(automaticRequestKey);
    } catch {
      /* Server receipts still survive when browser storage is unavailable. */
    }
  }
  useEffect(() => {
    try {
      remember(readAutomaticRequest(localStorage.getItem(automaticRequestKey)));
    } catch {
      /* Optional storage. */
    }
  }, []);
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 3000,
      timeoutMs: 10000,
      load: async (signal) => {
        const own = epoch.current;
        const response = await fetch('/api/optimizer/control', {
          cache: 'no-store',
          signal,
        });
        const value = await readStatusJSON(response, 'Manager controls');
        if (!validOptimizerControl(value))
          throw new ResponseValidationError(
            'optimizer-controls',
            'Waiting for a complete control status. No settings were changed.',
          );
        return { own, value };
      },
      onValue: ({ own, value }) => {
        if (
          own !== epoch.current ||
          pending.current ||
          value.at < lastReading.current
        )
          return;
        if (!optimizerControlFresh(value)) {
          setLoadError('Waiting for fresh status…');
          return;
        }
        lastReading.current = value.at;
        setState(value);
        setLoadError('');
        if (retry.current && optimizerRequestObserved(value, retry.current)) {
          remember(null);
          setActionError('');
          onChanged();
        }
      },
      onError: (error) => {
        if (!pending.current)
          setLoadError(
            error instanceof TypeError
              ? 'Status delayed · retrying'
              : error.message,
          );
      },
    });
  }, [active, visible, revision]);
  useEffect(() => {
    if (!active || !visible) return;
    let stop = false;
    const read = async () => {
      try {
        const response = await fetch('/api/model-control', { cache: 'no-store' });
        const value: unknown = await response.json();
        if (!stop && response.ok && validManualControl(value)) setManualState(value);
      } catch {
        /* the next read tries again */
      }
    };
    void read();
    const timer = setInterval(read, 3000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [active, visible, revision]);
 
  // Let the Manager run Recommended (native/recommend.py); it releases your pick.
  function follow(on: boolean) {
    if (!state) return;
    void managerAction(
      followRecommendedRequest(state, on, crypto.randomUUID()),
      'Couldn’t change it. Try again.',
      'Checking whether it went through…',
    );
  }
  // "Back to Recommended": your pick is released and the Manager runs Recommended again.
  function releasePin() {
    if (!state) return;
    void managerAction(
      releasePinRequest(state, crypto.randomUUID()),
      'Couldn’t release your pick. Try again.',
      'Checking whether it went through…',
    );
  }
  // "End trip" on a rule trip (Mac and phone): the Manager goes back to the home model and
  // that rule waits 60 minutes before it can switch again (BK Main decision 13).
  function endRuleTrip() {
    setRuleConfirm(false);
    void managerAction(
      endExcursionRequest(crypto.randomUUID()),
      'Couldn’t end the trip. Try again.',
      'Checking whether it went through…',
    );
  }
  // "End trial" on your trial (Mac and phone): the Manager goes back to the home model.
  function endTrial() {
    void managerAction(
      endTrialRequest(crypto.randomUUID()),
      'Couldn’t end the trial. Try again.',
      'Checking whether it went through…',
    );
  }
  async function managerAction(
    request: ReturnType<
      | typeof followRecommendedRequest
      | typeof releasePinRequest
      | typeof endTrialRequest
      | typeof endExcursionRequest
    >,
    failed: string,
    incomplete: string,
  ) {
    if (!state || pending.current || !optimizerControlFresh(state)) return;
    pending.current = true;
    epoch.current++;
    setSending(true);
    setActionError('');
    setRefusal(null);
    let reply: ActionReply | undefined;
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        signal: AbortSignal.timeout(15000),
        body: JSON.stringify(request),
      });
      reply = { status: response.status };
      const value = await response.json();
      reply.body = value;
      if (!response.ok) {
        const autopilot = autopilotRefusal(response.status, value);
        if (autopilot) {
          setRefusal(autopilot); // nothing was sent; the banner offers the choice
          return;
        }
        // A model change is running (e.g. the Manager started a switch), or another refusal
        // in the Mac app's words: shown, not a problem (actionFailure).
        throw new Error(readRefusal(response.status, value, failed).message);
      }
      if (!validOptimizerControl(value)) throw new Error(incomplete);
      if (value.at >= lastReading.current) {
        lastReading.current = value.at;
        setState(value);
        setLoadError('');
      }
      onChanged();
    } catch (error) {
      const failure = recordActionFailure(
        'models',
        actionFailure(error, reply),
      );
      setActionError(
        failure.message ??
          (error instanceof Error &&
          !['AbortError', 'TimeoutError'].includes(error.name)
            ? withoutCircularHint(error.message)
            : 'Interrupted · checking…'),
      );
    } finally {
      pending.current = false;
      epoch.current++;
      setSending(false);
      setRevision((n) => n + 1);
    }
  }
  function introChosen() {
    try {
      localStorage.setItem(introSeenKey, '1');
    } catch {
      /* Optional storage. */
    }
    setIntro(false);
    void confirmPreview(true);
  }

  async function setAutomatic(enabled: boolean) {
    if (!state || pending.current || (enabled && !optimizerControlFresh(state)))
      return;
    pending.current = true;
    epoch.current++;
    setSending(true);
    setActionError('');
    setRefusal(null);
    const request =
      retry.current?.enabled === enabled
        ? retry.current
        : automaticRequest(state, enabled, crypto.randomUUID());
    remember(request);
    let reply: ActionReply | undefined;
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        signal: AbortSignal.timeout(15000),
        body: JSON.stringify(request),
      });
      reply = { status: response.status };
      const value = await response.json();
      reply.body = value;
      if (!response.ok) {
        // A server error can follow admission. Keep the exact request until a
        // matching receipt or a definitive client rejection resolves it.
        if (response.status >= 400 && response.status < 500) remember(null);
        const autopilot = autopilotRefusal(response.status, value);
        if (autopilot) {
          setRefusal(autopilot); // nothing was sent; the banner offers the choice
          return;
        }
        throw new Error(
          readRefusal(
            response.status,
            value,
            'Couldn’t change the mode. Try again.',
          ).message,
        );
      }
      if (!validOptimizerControl(value))
        throw new Error('Checking whether it went through…');
      countFeature(enabled ? 'action.manager_on' : 'action.manager_off');
      if (!optimizerControlFresh(value))
        throw new Error('Checking the request…');
      if (value.at >= lastReading.current) {
        lastReading.current = value.at;
        setState(value);
        setLoadError('');
      }
      if (optimizerRequestObserved(value, request)) {
        remember(null);
        onChanged();
      }
    } catch (error) {
      const failure = recordActionFailure(
        'models',
        actionFailure(error, reply),
      );
      setActionError(
        failure.message ??
          (error instanceof Error &&
          !['AbortError', 'TimeoutError'].includes(error.name)
            ? withoutCircularHint(error.message)
            : 'Interrupted · checking…'),
      );
    } finally {
      pending.current = false;
      epoch.current++;
      setSending(false);
      setRevision((n) => n + 1);
    }
  }

  const stale = !!loadError || !optimizerControlFresh(state);
  const isOn = state?.automatic.mode === 'on';
  const preparing =
    state?.automatic.phase === 'starting' ||
    state?.automatic.phase === 'waiting';
  const blocked = state?.automatic.phase === 'blocked';
  const initialModels = state ? initialOptimizerModels(state) : [];
  // The Manager can hold one model.
  const fewestModels = 1;
  const canEnable =
    !!state?.automatic.canEnable &&
    (state.hasSavedPlan ||
      (state.firstPlan && initialModels.length >= fewestModels));
  const blockerAction = state?.automatic.blocker?.action;
  // A turn-on that failed (the server stops reporting it after 30 minutes): the page opens on
  // the Manager view with the reason and the retry, while Manual stays the marked mode. Not
  // for an Autopilot refusal (its own banner), nor once the person picked Manual or Cancel.
  const blockedLanding =
    failedTurnOn(state) &&
    !isOn &&
    !stale &&
    dismissedBlock !== (state?.automatic.intentId ?? 'blocked') &&
    !managerRefusal(state);
  // The Manager taking over from a selection it can't hold (a Gemma pair, 3+ models): the
  // button stays enabled and says what it does while it happens (Andrew, Oct 10).
  const takeover = !stale ? takeoverLine(state) : null;
  // A pick made under the Manager, switching now: the backend reads Off until it lands, then
  // the pick is the pin and the Manager is on again. Shown as Manual (pin) meanwhile.
  const pick =
    !isOn && !stale ? (readManagerSummary(state?.manager)?.pick ?? null) : null;
  // Manager strategy: Off, Manual (pin) or Manager on.
  const managerMode: 'off' | 'pin' | 'manager' = !isOn
    ? pick
      ? 'pin'
      : 'off'
    : manager?.pinned
      ? 'pin'
      : 'manager';
  // A pin (Manager on, your model kept) reads as Manual since 59 (BK Guardian, Oct 9); a
  // Change model trip on its way (a trial pick under the Manager) reads as the Manager.
  const applied59: Mode59 = autopilotView?.enrolled
    ? 'autopilot'
    : managerMode === 'manager' ||
        (!!pick && readManagerSummary(state?.manager)?.pickTrialHours != null)
      ? 'manager'
      : 'manual';
  const mode59: Mode59 = joining
    ? 'autopilot'
    : (preview?.mode ?? devView ?? (blockedLanding ? 'manager' : applied59));
  // The mode the chips mark as on: none while Darkbloom is joining (it is neither yet).
  const markedMode: Mode59 | null = joining ? null : applied59;
  const showProblem = problem && !preview && dismissedJoin !== problem.id ? problem : null;
  // On/Manager are off while Darkbloom Autopilot owns the models (or on 0.9.15), so the banner
  // shows from the status itself; a refused POST shows it too (`refusal`).
  const current = !stale ? managerRefusal(state) : null;
  // Enrolled: Now's Autopilot notice and the Manual/Manager preview carry Turn off, so the
  // status's own Autopilot banner would only repeat it.
  const banner =
    refusal ??
    (current &&
    !refusalKept(current) &&
    !(current.code === 'autopilot' && autopilotView?.enrolled)
      ? current
      : null);
  const now = state?.at ?? Date.now() / 1000;
  // "Checking readiness" never stands alone: remember since when this view has
  // seen the current model not ready (the manager's watchdog time wins).
  const notReady =
    state?.providerRunning && state.warmup?.status !== 'ready'
      ? `${state.currentModel}:${state.warmup?.status ?? ''}`
      : null;
  const seen = useRef<{ key: string; at: number } | null>(null);
  if (!notReady) seen.current = null;
  else if (seen.current?.key !== notReady && state)
    seen.current = { key: notReady, at: state.at };
  const ready = readinessOf({
    providerRunning: stale ? null : state?.providerRunning,
    warmup: state?.warmup,
    watchdog:
      manager?.active && manager.watchdog?.darkSince != null
        ? manager.watchdog
        : null,
    seen: seen.current?.at,
    // The one Idle test (lib/glossary macStateFromPace): no paid job in 10 min, else a zero
    // Now ¢/h when the count is unknown.
    idle: macStateFromPace(true, nowRate, recentPaidJobs) === 'Idle',
    // Paid in the last 10 min: Serving, whatever the warm-up check says.
    recentPaidJobs,
  });
  // "Manual mode." is the old name for Off.
  const detail = withoutCircularHint(
    state?.automatic.detail.replace(/^Manual mode\.\s*/, ''),
  );
  // Darkbloom's names for the models: one name per model on every screen (lib/model-label.ts).
  rememberModelNames(state?.models);
  const names = Object.fromEntries(
    (state?.models ?? []).map((m) => [m.id, m.name]),
  );
  // The manager card replaces the status line once the manager is on: also while it
  // waits for readiness or recovers ('waiting'), but not while On is being turned on.
  const turningOn = onPending(state);
  const showManagerCard =
    mode59 === 'manager' &&
    !!manager && isOn && !turningOn && !stale && !sending && !uncertain;
  const pickName = pick ? shortModel(pick) : '';
  const pickTrial = pick
    ? (readManagerSummary(state?.manager)?.pickTrialHours ?? null)
    : null;
  const label = shortModel;
  const trial = !stale
    ? trialBanner(manager, state?.currentModel, label)
    : null;
  // Your trial with the Manager off (Andrew, Oct 6: "run models for a certain period of time
  // before switching back"): the countdown line and End trial.
  const manualTrial =
    !stale && !trial
      ? manualTrialBanner(state?.manualTrial, state?.currentModel, label, now)
      : null;
  const ruleTrip = !stale
    ? ruleBanner(manager, state?.currentModel, label)
    : null;
  // Switch rules (beta 52): who decides with the Manager on.
  const rules = manager?.rules ?? null;
  const rulesLine = rulesModeText(
    rules,
    manager?.home ? label(manager.home.model) : null,
  );
  const managerCopy = {
    off: 'BloomGauge won’t switch models on its own. If a model you pick can’t load, it goes back to the one that was running.',
    pin: pick
      ? `Switching to ${pickName}. Once it’s ready it’s your pick: kept running and restored if it fails.`
      : `BloomGauge keeps ${manager?.home ? shortModel(manager.home.model) : 'your pick'} running and restores it if it fails. It never switches away from your pick.`,
    manager:
      rules?.mode === 'mine'
        ? rulesLine
        : `BloomGauge keeps the best model for this Mac running and recovers by itself after a failed switch.${rulesLine ? ` ${rulesLine}` : ''}`,
  }[managerMode];
  // What is applied now, and the preview over it (lib/mode-confirm.ts).
  const applied: Applied = {
    mode: applied59,
    serving: manualState
      ? servingSet(manualState)
      : state?.currentModel
        ? [state.currentModel]
        : [],
    running: manualState
      ? manualState.providerControl.status !== 'stopped'
      : !!state?.providerRunning,
    // Before the full Manager view arrives (~12 s), the 3-second status already says what the
    // Manager runs and whether it is your pick (QA b6324f57 #1: Recommended showed selected
    // until then while your pick held).
    home: manager ? (manager.home?.model ?? null) : (summary?.home ?? null),
    following: !!manager?.following?.on,
    recommended: manager?.recommended?.model ?? null,
    held: manager
      ? HELD_SOURCES.includes(manager.home?.source ?? '')
      : !!summary?.pinned || HELD_SOURCES.includes(summary?.homeSource ?? ''),
    takeover: !isOn ? (state?.automatic.takeover?.target ?? null) : null,
    enrolled: !!autopilotView?.enrolled,
    canJoin: !!autopilotView?.canJoin && !autopilotView.joinNote,
    firstPlan: !!state?.firstPlan,
    // Why the Manager can't come on (e.g. 2+ models and no saved plan): its one line.
    managerBlock:
      !isOn && state && !stale && !canEnable && !retry.current?.enabled
        ? withoutCircularHint(state.automatic.detail) ||
          'The Manager can’t start now.'
        : null,
    pickClears: state?.automatic.blocker?.code === 'wider-list',
    current: state?.currentModel ?? null,
    endable: !!(trial || ruleTrip),
  };
  const shownPreview = preview ?? startPreview(mode59, applied);
  // The landing on a failed turn-on has one button, Try turning on again, not a second
  // Confirm for the same turn-on.
  const line = state && !(blockedLanding && !preview)
    ? confirmText(applied, shownPreview, (id) => names[id] ?? shortModel(id))
    : null;
  function dismissBlock() {
    if (blockedLanding) setDismissedBlock(state?.automatic.intentId ?? 'blocked');
  }
  function choosePreview(mode: Mode59) {
    setConfirmError('');
    confirmRetry.current = null;
    if (mode === 'manual') dismissBlock();
    setPreview(mode === applied59 ? null : startPreview(mode, applied, preview));
  }
  function cancelPreview() {
    setConfirmError('');
    confirmRetry.current = null;
    dismissBlock();
    setPreview(null);
  }
  // Confirm: ONE request with its ID (native/mode_confirm.py; Autopilot: its own Join request).
  async function confirmPreview(skipIntro = false, pairOk = false) {
    const p = shownPreview;
    if (!state || !line?.ready || pending.current) return;
    if (!pairOk) {
      const ask = pairQuestion(
        applied,
        p,
        (id) => names[id] ?? shortModel(id),
        manualState ? setMemory(manualState.models, p.picks) : null,
      );
      if (ask) {
        setPairAsk(ask);
        return;
      }
    }
    setPairAsk(null);
    if (p.mode === 'manager' && applied59 !== 'manager' && state.firstPlan && !skipIntro) {
      let seen = false;
      try {
        seen = localStorage.getItem(introSeenKey) === '1';
      } catch {
        /* Optional storage. */
      }
      if (!seen) {
        setIntro(true);
        return;
      }
    }
    const key = JSON.stringify(p);
    const requestId =
      confirmRetry.current?.key === key
        ? confirmRetry.current.id
        : crypto.randomUUID();
    confirmRetry.current = { key, id: requestId };
    pending.current = true;
    epoch.current++;
    setConfirmBusy(true);
    setConfirmError('');
    setRefusal(null);
    let reply: ActionReply | undefined;
    try {
      if (p.mode === 'autopilot') {
        // The reply already says the Join is working: show it now, not at the next 15 s read.
        setAutopilotView(await joinAutopilot(requestId));
        setDismissedJoin('');
        countFeature('action.autopilot_on');
      } else {
        const body =
          p.mode === 'manual'
            ? manualConfirmBody({
                preview: p,
                requestId,
                expectedControl: state.controlVersion,
                expectedProvider: manualState?.providerControl.version ?? '',
                expectedSession: manualState?.session ?? '',
                verifyRuntime: !!manualState?.models.some(
                  (m) => p.picks.includes(m.id) && m.requiresRuntimeVerification,
                ),
              })
            : managerConfirmBody({
                applied,
                preview: p,
                requestId,
                expectedControl: state.controlVersion,
                expectedProvider: state.providerVersion,
                firstPlan: state.firstPlan
                  ? {
                      models: initialOptimizerModels(state),
                      demandPolicy: state.demandPolicy,
                    }
                  : null,
              });
        const response = await fetch('/api/optimizer/control', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'optimizer',
          },
          signal: AbortSignal.timeout(15000),
          body: JSON.stringify(body),
        });
        reply = { status: response.status };
        const value = await response.json();
        reply.body = value;
        if (!response.ok) {
          // Refused: nothing was changed, so a new choice gets a new ID.
          if (response.status < 500) confirmRetry.current = null;
          const autopilot = autopilotRefusal(response.status, value);
          if (autopilot) {
            setRefusal(autopilot); // nothing was sent; the banner offers the choice
            return;
          }
          throw new Error(
            readRefusal(response.status, value, 'Couldn’t confirm. Try again.')
              .message,
          );
        }
        if (validOptimizerControl(value) && value.at >= lastReading.current) {
          lastReading.current = value.at;
          setState(value);
          setLoadError('');
        }
        if (p.mode === 'manager' && applied59 !== 'manager')
          countFeature('action.manager_on');
        if (p.mode === 'manual' && applied59 === 'manager')
          countFeature('action.manager_off');
      }
      confirmRetry.current = null;
      setPreview(null);
      onChanged();
    } catch (error) {
      const failure = recordActionFailure(
        'models',
        actionFailure(error, reply),
      );
      const lost =
        !(error instanceof Error) ||
        ['AbortError', 'TimeoutError', 'TypeError', 'ServerError'].includes(
          error.name,
        );
      setConfirmError(
        failure.message ??
          (lost
            ? 'Interrupted. Try again; nothing is sent twice.'
            : withoutCircularHint((error as Error).message)),
      );
    } finally {
      pending.current = false;
      epoch.current++;
      setConfirmBusy(false);
      setRevision((n) => n + 1);
    }
  }
  /** "On now" / "Preview" on the mode buttons while a preview shows (the mock's words), and the
   * check on the mode that's on (pass 3: the selected tile read as a faint fill). */
  const modeTag = (m: Mode59) => (
    <>
      {state && m === markedMode && (
        <CircleCheck className="mode-check" aria-hidden="true" />
      )}
      {joining ? (
        m === 'autopilot' ? (
          <em className="mode-tag joining">Joining</em>
        ) : null
      ) : preview && m === preview.mode && m !== applied59 ? (
        <em className="mode-tag">Preview</em>
      ) : preview && m === applied59 ? (
        <em className="mode-tag">On now</em>
      ) : null}
    </>
  );
  /** The mode card's refresh: Refresh status in the model controls asks it with their own
   * (polish 1.62, 14: one button, the same two requests; it waits while `sending`). */
  async function checkAgain() {
    if (pending.current) return;
    // An unresolved mutation is reconciled by GET; Refresh is a different request
    // and must not overwrite its receipt or erase an authoritative rejection.
    if (retry.current) {
      setRevision((n) => n + 1);
      return;
    }
    pending.current = true;
    epoch.current++;
    setSending(true);
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        signal: AbortSignal.timeout(10000),
        body: JSON.stringify({
          action: 'refresh',
          requestId: crypto.randomUUID(),
          expectedControl: state?.controlVersion ?? '',
        }),
      });
      const value = await response.json();
      if (
        !response.ok ||
        !validOptimizerControl(value) ||
        !optimizerControlFresh(value)
      )
        throw new Error('Can’t refresh yet · retrying');
      if (value.at >= lastReading.current) {
        lastReading.current = value.at;
        setState(value);
        setLoadError('');
      }
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : 'Could not refresh controls.',
      );
    } finally {
      pending.current = false;
      epoch.current++;
      setSending(false);
      setRevision((n) => n + 1);
    }
  }
  // A running trial (yours with the Manager on or off) or a rule trip: End trial or End trip,
  // one button each (BK Onboarding review, Oct 6). In the Manager card the button sits in the
  // trip's own row and its headline already names the trip; elsewhere (Manual, or the card not
  // showing) a line with the title and the button goes directly under the model row.
  const endTrialButton =
    trial && !trial.ending ? (
      <Button variant="outline" disabled={sending || stale} onClick={endTrial}>
        End trial
      </Button>
    ) : null;
  const endTripAction =
    ruleTrip && !ruleTrip.ending ? (
      ruleConfirm ? (
        <span className="provider-actions">
          <small>
            Back to {ruleTrip.home ? label(ruleTrip.home) : 'the Manager’s model'}{' '}
            now? The rule then waits 60 min.
          </small>
          <Button
            variant="outline"
            disabled={sending || stale}
            onClick={endRuleTrip}
          >
            End trip
          </Button>
          <Button
            variant="ghost"
            disabled={sending}
            onClick={() => setRuleConfirm(false)}
          >
            Cancel
          </Button>
        </span>
      ) : (
        <Button
          variant="outline"
          disabled={sending || stale}
          onClick={() => setRuleConfirm(true)}
        >
          End trip
        </Button>
      )
    ) : null;
  const banners = (inCard: boolean) => (
    <>
      {/* Your trial (Mac and phone): what runs, when it goes back, and End trial. */}
      {!inCard && trial && (
        <output className="notice manager-trial" aria-live="polite">
          <strong>{trial.title}</strong>
          {endTrialButton}
        </output>
      )}
      {manualTrial && (
        <output
          className="notice manager-trial manual-trial"
          aria-live="polite"
        >
          <strong>{manualTrial.title}</strong>
          {!manualTrial.ending && (
            <Button
              variant="outline"
              disabled={sending || stale}
              onClick={endTrial}
            >
              End trial
            </Button>
          )}
        </output>
      )}
      {/* A trip your switch rule started (Mac and phone): the rule, and End trip. */}
      {!inCard && ruleTrip && (
        <output className="notice manager-trial" aria-live="polite">
          <strong>{ruleTrip.title}</strong>
          {endTripAction}
        </output>
      )}
    </>
  );
  // The Manager's status line while it isn't on yet (or its card can't show): what it does now.
  const managerStatus = showManagerCard ? (
    <ManagerStatusCard
      view={manager!}
      currentModel={state?.currentModel}
      readiness={ready}
      now={now}
      names={names}
      onFollow={isOn && !stale ? follow : undefined}
      onReleasePin={isOn && !stale ? releasePin : undefined}
      busy={sending}
      // No Serving now row (Oct 30 pass): the status card at the top and the Models card's
      // serving line already say whether the model is ready, and why not.
      serving={false}
      trialAction={endTrialButton}
      ruleAction={endTripAction}
      onOpenRules={onOpenRules}
      confirmation={confirmation}
    />
  ) : (
    <div
      className={`optimizer-primary-status ${blocked ? 'attention' : ''}`}
      role="status"
      aria-live="polite"
    >
      {(sending || preparing) && <LoaderCircle className="spin" size={18} />}
      <div>
        <strong>
          {sending
            ? 'Saving your choice…'
            : uncertain
              ? 'Checking your request'
              : !visible
                ? 'View in background'
                : stale
                  ? state
                    ? 'Last confirmed mode'
                    : loadError
                      ? 'Status unavailable'
                      : 'Connecting…'
                  : pick
                    ? pickTrial != null
                      ? `Starting a trial of ${pickName}`
                      : `Switching to your pick, ${pickName}`
                    : !isOn && state?.automatic.phase === 'manual'
                      ? state.providerRunning
                        ? 'Off · model running'
                        : 'Off · Darkbloom stopped'
                      : isOn && !turningOn
                        ? 'Manager on'
                        : turningOn
                          ? 'Turning the Manager on'
                          : optimizerPhaseLabel(state!)}
        </strong>
        <p>
          {uncertain
            ? 'Unconfirmed · checking. Retrying is safe.'
            : actionError ||
              (!connectionError && loadError) ||
              (stale || pick ? '' : detail)}
        </p>
      </div>
    </div>
  );
  // No supported model downloaded yet: one line in the Models card. Darkbloom not set up says
  // so once instead, with its setup link (notSetUp below); polish 1.62.
  const noModels = !stale &&
    state?.firstPlan &&
    initialModels.length < fewestModels &&
    state.automatic.blocker?.code !== 'provider-setup' && (
      <p className="footnote">Download a supported model in Darkbloom.</p>
    );
  // Darkbloom isn't set up yet (Overview shows its setup card, or Darkbloom can't be read on
  // this Mac): one line instead of controls that can't work (DESIGN.md §2 rule 4), in the Models
  // card and, in Manager mode, the Manager card. #controls lands on it.
  const notSetUp =
    setupCard.card !== null ||
    manualState?.providerControl.status === 'unavailable' ||
    (!stale && state?.automatic.blocker?.code === 'provider-setup');
  if (notSetUp)
    return (
      <>
        <StdCard title="Models" className="optimizer-main-control">
          <p id="controls" className="control-setup-first">
            Available once Darkbloom is set up. <SetupStepsLink />
          </p>
        </StdCard>
        {mode59 === 'manager' && (
          <StdCard title="Manager" className="optimizer-manager-card">
            <p className="control-setup-first">
              Available once Darkbloom is set up. <SetupStepsLink />
            </p>
          </StdCard>
        )}
      </>
    );
  // Control › Now (1.62 polish, Andrew Oct 19): the Models card (who picks, that mode's choices,
  // Confirm, what's serving, Model & service details last), then the Manager card in Manager
  // mode only (its status, trips, the evidence switch and the plan).
  return (
    <>
      <StdCard
        title="Models"
        // The mode's explanation, the card's one ⓘ (TRIM rule 1).
        info={state && !stale ? managerCopy : undefined}
        infoLabel="About this mode"
        className="optimizer-main-control"
      >
        <p className="optimizer-mode-label">Who picks the models</p>
        <div
          className="optimizer-mode-picker manager-modes"
          role="group"
          aria-label="Manager mode"
        >
          <button
            type="button"
            aria-pressed={mode59 === 'manual'}
            className={markedMode === 'manual' ? 'mode-current' : undefined}
            disabled={!state || confirmBusy || !!joining}
            onClick={() => choosePreview('manual')}
          >
            <MapPin size={20} />
            <span>
              <strong>Manual</strong>
              <small>You pick the models</small>
              {modeTag('manual')}
            </span>
          </button>
          <button
            type="button"
            aria-pressed={mode59 === 'manager'}
            className={markedMode === 'manager' ? 'mode-current' : undefined}
            disabled={
              !state ||
              confirmBusy ||
              !!joining ||
              // Previewable while blocked: the preview says why (Confirm disabled).
              (applied59 !== 'manager' && !isOn && stale)
            }
            onClick={() => choosePreview('manager')}
          >
            <ShieldCheck size={20} />
            <span>
              <strong>Manager</strong>
              <small>{takeover ?? 'Keeps the best model running'}</small>
              {modeTag('manager')}
            </span>
          </button>
          <button
            type="button"
            aria-pressed={mode59 === 'autopilot'}
            className={
              joining
                ? 'mode-joining'
                : markedMode === 'autopilot'
                  ? 'mode-current'
                  : undefined
            }
            disabled={
              !state || confirmBusy || !!autopilotView?.enrolled || !!joining
            }
            onClick={() => choosePreview('autopilot')}
          >
            {joining ? (
              <LoaderCircle size={20} className="spin" />
            ) : (
              <Plane size={20} />
            )}
            <span>
              <strong>Autopilot</strong>
              <small>Shadow mode for now</small>
              {modeTag('autopilot')}
            </span>
          </button>
        </div>
        {mode59 === 'manual' && (
          <ManualModelsMenu
            state={manualState}
            preview={shownPreview}
            onPreview={setPreview}
            thenBlocked={thenUnavailable(applied)}
          />
        )}
        {mode59 === 'autopilot' && !joining && (
          <>
            <p className="notice autopilot-shadow-notice" role="note">
              {AUTOPILOT_SHADOW_NOTICE}
            </p>
            {/* Andrew, Oct 9: Keep this Mac earning is BloomGauge's, in every mode. */}
            <p className="footnote">{AUTOPILOT_MODE_LINE}</p>
            <AutopilotSetting anchor="autopilot-mode" joinButton={false} />
          </>
        )}
        {/* The Manager runs Recommended or a model you pick (Andrew, Oct 29). */}
        {mode59 === 'manager' && state && (
          <ManagerChoices
            models={state.models}
            pool={state.selected}
            home={applied.home}
            recommended={applied.recommended ?? null}
            preview={shownPreview}
            onPreview={setPreview}
            disabled={confirmBusy}
          />
        )}
        {/* A running trial or timed run: its line with End trial, in Manual too (the Manager
            card has its own). */}
        {mode59 !== 'manager' && banners(false)}
        {joining ? (
          <JoinProgress
            command={joining}
            at={autopilotView?.at ?? now}
            onCancel={() =>
              void cancelAutopilotJoin(joining.id)
                .then(setAutopilotView)
                .catch(() => {})
            }
          />
        ) : showProblem ? (
          <JoinProblem
            command={showProblem}
            onDismiss={() => setDismissedJoin(showProblem.id)}
            onRetry={() => {
              if (showProblem.status === 'failed') choosePreview('autopilot');
              else void refreshAutopilot().then((v) => v && setAutopilotView(v));
            }}
          />
        ) : autopilotView?.enrolled &&
          preview &&
          preview.mode !== 'autopilot' ? (
          // Andrew, Oct 29: the way back from Autopilot is the chip itself. Turn off here, then
          // the same preview's Confirm applies Manual or the Manager.
          <div
            className="mode-confirm-bar autopilot-way-back"
            role="group"
            aria-label="Leave Autopilot"
          >
            <p role="status">{wayBackLine(preview.mode)}</p>
            <TurnOff
              view={autopilotView}
              onView={setAutopilotView}
              extra={
                <Button variant="outline" onClick={cancelPreview}>
                  Cancel
                </Button>
              }
            />
          </div>
        ) : (
          <>
          {pairAsk && (
            <div className="notice warning pair-question" role="alertdialog" aria-label={pairAsk.title}>
              <p>
                <strong>{pairAsk.title}</strong> {pairAsk.detail}
              </p>
              <div className="pair-question-actions">
                <Button onClick={() => void confirmPreview(true, true)} disabled={confirmBusy}>
                  Run together
                </Button>
                <Button variant="outline" onClick={() => setPairAsk(null)}>
                  Go back
                </Button>
              </div>
            </div>
          )}
          <ConfirmBar
            // Polish 1.62 (21): no bar with nothing to confirm (lib/mode-confirm confirmBarLine).
            line={confirmBarLine(line, applied, preview)}
            busy={confirmBusy}
            error={confirmError}
            onCancel={cancelPreview}
            onConfirm={() => void confirmPreview()}
          />
          </>
        )}
        {/* The model controls (#controls), right under the modes so they sit above the fold:
            what's serving with Stop Darkbloom, the warm-up card and Model & service details
            (Refresh status, cache cleanup), in every mode. */}
        <div id="controls" className="optimizer-manual-inline">
          <ManualModelControl
            connectionError={connectionError || loadError}
            managed={isOn || !!pick}
            nowRate={nowRate}
            recentPaidJobs={recentPaidJobs}
            serving={serving}
            at={at}
            manager={isOn ? manager : null}
            // While Autopilot joins, its own bar says it: no second line about a model switch.
            activity={joining ? 'none' : 'busy'}
            onRefresh={() => void checkAgain()}
            refreshBusy={sending}
          >
            {!isOn && !stale && lastPause && now - lastPause.at < 86400 && (
              <p className="notice manager-paused" role="status">
                <strong>
                  The Manager turned itself off at{' '}
                  {new Date(lastPause.at * 1000).toLocaleTimeString([], {
                    hour: 'numeric',
                    minute: '2-digit',
                  })}
                  .
                </strong>{' '}
                {withoutCircularHint(lastPause.detail)}
              </p>
            )}
            {banner && (
              <AutopilotRefusalNotice
                refusal={banner}
                onClose={() => {
                  keepRefusal(banner);
                  setRefusal(null);
                  setKept((n) => n + 1);
                }}
              />
            )}
            {noModels}
            {more}
          </ManualModelControl>
        </div>
      </StdCard>
      {mode59 === 'manager' && (
        <StdCard title="Manager" className="optimizer-manager-card">
          {managerStatus}
          {banners(showManagerCard)}
          {/* Polish 1.62 (14): no separate Check again; Refresh status in Model & service
              details re-reads this card too. */}
          {blocked &&
            blockerAction === 'retry' &&
            canEnable &&
            !stale &&
            !uncertain && (
              <div className="optimizer-status-actions">
                <Button
                  variant="outline"
                  disabled={sending}
                  onClick={() => setAutomatic(true)}
                >
                  Try turning on again
                </Button>
              </div>
            )}
          {/* Nothing to retry from here: the fix is on the Mac, in the model controls above. */}
          {blocked &&
            !stale &&
            (blockerAction === 'controller' || blockerAction === 'manual') && (
              <>
                <p className="footnote">
                  Check Darkbloom under Model &amp; service details on this
                  page, then turn the Manager on again.
                </p>
                <Button
                  variant="outline"
                  onClick={() =>
                    document
                      .getElementById('controls')
                      ?.scrollIntoView({ behavior: 'smooth' })
                  }
                >
                  Go to Model &amp; service details
                </Button>
              </>
            )}
          {!stale && blockerAction === 'configure' && (
            <Button variant="outline" onClick={onSettings}>
              Review settings
            </Button>
          )}
          {/* foot: a hairline between the status's facts and these rows. */}
          <StdRows foot>
            {plan && <div id="optimizer-plan">{plan}</div>}
          </StdRows>
        </StdCard>
      )}
      <OptimizerIntro
        open={intro}
        onClose={() => setIntro(false)}
        onChoose={introChosen}
      />
    </>
  );
}
