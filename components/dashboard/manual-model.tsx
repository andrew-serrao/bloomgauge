'use client';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  CircleAlert,
  CircleCheck,
  LoaderCircle,
  RefreshCw,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  actionFailure,
  recordActionFailure,
  type ActionReply,
} from '@/lib/support-issues';
import {
  ResponseValidationError,
  startChartPolling,
} from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { liveStatus } from '@/lib/live-status';
import { StatusLight } from './status-light';
import { readStatusJSON } from '@/lib/connection-status';
import {
  validManualControl,
  manualControlFresh,
  currentManualWarmup,
  manualBlocker,
  manualRequestObserved,
  manualRequestKey,
  readManualRequest,
  readRefusal,
  serviceNotes,
  type ManualControl,
  type ManualRequest,
  pickResultStillTrue,
} from '@/lib/manual-control';
import { modelActivity } from '@/lib/model-activity';
import { useScreenActive, useAppNavigation } from './app-navigation';
import { shortModel, num } from './shared';
import { labelIds, rememberModelNames } from '@/lib/model-label';
import { macStateFromPace } from '@/lib/glossary';
import { ModelWarmup } from './model-warmup';
import { useSwitchReadout } from '@/lib/switch-readout-store';
import { pillView } from '@/lib/switch-readout-view';
import './switch-readout.css';
import { ModelLines } from './model-lines';
import { CacheRecoveryPermission } from './cache-recovery-permission';
import { withoutCircularHint, type ManagerView } from '@/lib/optimizer-manager';
import { SetupStepsLink } from './darkbloom-setup';
import { servingSet } from './manual-models-menu';
import { ActionRow, FoldRow } from './std-rows';
import { AutopilotRefusalNotice } from './autopilot-card';
import {
  autopilotRefusal,
  keepRefusal,
  modelControlsRefusal,
  refusalKept,
  type AutopilotRefusal,
} from '@/lib/autopilot';

export function ManualModelControl({
  connectionError = '',
  managed: managedProp = false,
  nowRate = null,
  recentPaidJobs = null,
  serving = null,
  at,
  manager = null,
  activity: activityShown = 'always',
  onRefresh,
  refreshBusy = false,
  children = null,
}: {
  connectionError?: string;
  /** The manager is on: a pick becomes the pinned model and automatic control continues. */
  managed?: boolean;
  /** This Mac's Now ¢/h (30 min; null: no live reading), for Serving vs Idle. */
  nowRate?: number | null;
  /** This Mac's paid jobs in the last 10 min (null: unknown): decides Serving vs Idle when
   * known (lib/glossary macStateFromPace). */
  recentPaidJobs?: number | null;
  /** The snapshot's provider.servingNow (a request in flight) and its clock: an Idle Mac that
   * works on a request says so instead of "Waiting for paid jobs" (lib/working-line). */
  serving?: unknown;
  at?: number;
  /** Why a pick must wait (e.g. the manager is still turning on). */
  /** The Manager's view, for the line at the top saying what it is doing (null: none). */
  manager?: ManagerView | null;
  /**
   * The line at the top: 'always', or only while a change is running ('busy': the Manager's
   * own card above already says what it is doing).
   */
  activity?: 'always' | 'busy' | 'none';
  /** Refresh status also asks this (the mode card's own refresh, OptimizerControl): one
   * button for the card, the same two requests as before (polish 1.62, 14). */
  onRefresh?: () => void;
  /** That refresh, or another request of the mode card, is running: Refresh status waits. */
  refreshBusy?: boolean;
  /** The Models card's own lines that apply now (its notices, Models held at once), shown
   * above Model & service details, which stays last. */
  children?: ReactNode;
}) {
  const navigation = useAppNavigation(),
    visible = usePageVisible(),
    active = useScreenActive();
  const [data, setData] = useState<ManualControl | null>(null),
    [model, setModel] = useState('');
  const [busy, setBusy] = useState(false),
    [uncertain, setUncertain] = useState(false);
  const [loadError, setLoadError] = useState(''),
    [actionError, setActionError] = useState('');
  // Refused because of Darkbloom Autopilot (nothing sent): a banner with the choice.
  const [refusal, setRefusal] = useState<AutopilotRefusal | null>(null);
  const [, setKept] = useState(0); // "Keep Autopilot" re-renders without the banner
  const [revision, setRevision] = useState(0),
    [clock, setClock] = useState(Date.now() / 1000);
  const [stopConfirmation, setStopConfirmation] =
    useState<ManualRequest | null>(null);
  const [ownRequestId, setOwnRequestId] = useState('');
  const [permissionBusy, setPermissionBusy] = useState(false);
  const pending = useRef(false),
    epoch = useRef(0),
    lastReading = useRef(0),
    chosen = useRef(false);
  const retry = useRef<ManualRequest | null>(null);
  function remember(request: ManualRequest | null) {
    retry.current = request;
    setUncertain(!!request);
    try {
      if (request)
        localStorage.setItem(manualRequestKey, JSON.stringify(request));
      else localStorage.removeItem(manualRequestKey);
    } catch {
      /* Matching server receipts still reconcile this tab. */
    }
    window.dispatchEvent(new Event('bloom-manual-request'));
  }
  function accept(value: ManualControl) {
    if (!manualControlFresh(value)) {
      setLoadError('Waiting for fresh status…');
      return;
    }
    if (value.at < lastReading.current) return;
    lastReading.current = value.at;
    setData(value);
    setLoadError('');
    setClock(Date.now() / 1000);
    if (!chosen.current) {
      const initial =
        value.queuedModel ||
        value.switchingModel ||
        value.providerControl.model ||
        value.currentModel;
      if (initial && value.models.some((m) => m.id === initial)) {
        setModel(initial);
        chosen.current = true;
      }
    }
    if (retry.current && manualRequestObserved(value, retry.current)) {
      setOwnRequestId(retry.current.requestId);
      remember(null);
      setActionError('');
      setStopConfirmation(null);
    }
  }
  useEffect(() => {
    function restore() {
      try {
        const saved = readManualRequest(localStorage.getItem(manualRequestKey));
        retry.current = saved;
        setUncertain(!!saved);
        if (saved) {
          setOwnRequestId(saved.requestId);
          if (saved.action === 'select') {
            setModel(saved.model);
            chosen.current = true;
          }
        }
      } catch {
        /* Optional browser storage. */
      }
    }
    restore();
    window.addEventListener('bloom-manual-request', restore);
    window.addEventListener('storage', restore);
    return () => {
      window.removeEventListener('bloom-manual-request', restore);
      window.removeEventListener('storage', restore);
    };
  }, [active]);
  useEffect(() => {
    if (!active || !visible) return;
    const timer = setInterval(() => setClock(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [active, visible]);
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 2000,
      timeoutMs: 10000,
      load: async (signal) => {
        const own = epoch.current;
        const response = await fetch('/api/model-control', {
          cache: 'no-store',
          signal,
        });
        const value = await readStatusJSON(response, 'Model status');
        if (!validManualControl(value))
          throw new ResponseValidationError(
            'model-controls',
            'Waiting for fresh status…',
          );
        return { own, value };
      },
      onValue: ({ own, value }) => {
        if (!pending.current && own === epoch.current) accept(value);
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

  async function send(
    request: ManualRequest | { action: 'cancel' | 'anyway'; requestId: string },
  ) {
    if (pending.current) return;
    pending.current = true;
    epoch.current++;
    setBusy(true);
    setActionError('');
    setRefusal(null);
    let reply: ActionReply | undefined;
    if ('expectedProvider' in request) {
      remember(request);
      setOwnRequestId(request.requestId);
    }
    try {
      const response = await fetch('/api/model-control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'manual-model',
        },
        body: JSON.stringify(request),
      });
      reply = { status: response.status };
      const value: unknown = await response.json();
      reply.body = value;
      if (!response.ok) {
        // A structured client rejection is definitive. Server/transport failures
        // can happen after admission, so retain the exact UUID and target.
        if (response.status >= 400 && response.status < 500) {
          remember(null);
          setStopConfirmation(null);
        }
        // Darkbloom Autopilot owns the models (or 0.9.15 can't take commands): not a
        // problem to report; the banner says why and offers the choice.
        const autopilot = autopilotRefusal(response.status, value);
        if (autopilot) {
          setRefusal(autopilot);
          return;
        }
        const refusal = readRefusal(
          response.status,
          value,
          'Couldn’t complete that. Checking status…',
        );
        // Another change started first (a Manager move between readings): say what to
        // wait for. Expected, like any refusal in the Mac app's words (actionFailure), so
        // it is not reported as a problem.
        throw Error(
          refusal.busy && request.action === 'select'
            ? `Your pick didn’t go through. ${refusal.message}`
            : refusal.message,
        );
      }
      if (!validManualControl(value))
        throw Error('Checking whether it went through…');
      accept(value);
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
      setBusy(false);
      setRevision((n) => n + 1);
    }
  }
  async function refreshStatus() {
    if (pending.current) return;
    if (
      retry.current ||
      data?.providerControl.operationPending ||
      data?.queuedModel ||
      data?.switching ||
      (data?.selectionResult &&
        ['queued', 'working'].includes(data.selectionResult.status))
    ) {
      setRevision((n) => n + 1);
      return;
    }
    pending.current = true;
    epoch.current++;
    setBusy(true);
    try {
      const response = await fetch('/api/model-control', {
        method: 'POST',
        signal: AbortSignal.timeout(10000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'manual-model',
        },
        body: JSON.stringify({ action: 'refresh' }),
      });
      const value: unknown = await response.json();
      if (!response.ok || !validManualControl(value))
        throw Error(
          'Waiting for fresh status…',
        );
      accept(value);
      setActionError('');
    } catch (error) {
      setLoadError(
        error instanceof Error
          ? error.message
          : 'Status delayed · retrying',
      );
    } finally {
      pending.current = false;
      epoch.current++;
      setBusy(false);
      setRevision((n) => n + 1);
    }
  }
  /** Refresh status: this control's refresh, then the mode card's (onRefresh). */
  function refreshBoth() {
    void refreshStatus();
    onRefresh?.();
  }
  const provider = data?.providerControl,
    stopped = provider?.status === 'stopped';
  const fresh = !loadError && manualControlFresh(data, clock);
  // Enrolled in Darkbloom Autopilot (or 0.9.15): picks and Start are off, so the banner shows
  // before any pick, from the status itself; a refused POST shows it too (`refusal`).
  const refusedNow = fresh ? modelControlsRefusal(data) : null;
  const enrolled = refusedNow?.code === 'autopilot';
  const banner =
    refusal ??
    (refusedNow &&
    !refusalKept(refusedNow) &&
    !(
      enrolled &&
      data &&
      data.models.some((m) => m.afterAutopilot)
    )
      ? refusedNow
      : null);
  // A pick made under the Manager reads Off in the backend until it lands; it is still managed.
  const managed = managedProp || (fresh && !!data?.managerPick);
  const operating =
    !!provider?.operationPending ||
    !!data?.queuedModel ||
    !!data?.switching ||
    (!!data?.selectionResult &&
      ['queued', 'working'].includes(data.selectionResult.status));
  const warmup = fresh ? currentManualWarmup(data) : undefined;
  // Paid in the last 10 min: Serving, whatever the warm-up check says (lib/optimizer-manager
  // readiness); BloomGauge's own load still says Loading. Only without a switch readout.
  const paid =
    recentPaidJobs != null && recentPaidJobs > 0 && warmup?.status !== 'warming';
  // 1.61: while the collector sends a fresh switch readout, the MODEL pill is its word:
  // Serving needs the model in memory, and a payment alone turns nothing green. Stopped and
  // Not set up are the person's own state and stay.
  const readout = useSwitchReadout('card', active && visible)?.readout;
  const readoutPill =
    fresh && readout && !stopped && provider?.status !== 'unavailable'
      ? pillView(
          readout,
          macStateFromPace(true, nowRate, recentPaidJobs) === 'Idle',
        )
      : null;
  const target = data?.models.find((m) => m.id === model);
  const blocker = manualBlocker(data, model, clock);
  const locked = busy || uncertain || operating || permissionBusy;
  // One name per model (lib/model-label.ts): Darkbloom's catalog name when known
  // ("Qwen 3.8 27B"), else the name made from the id.
  rememberModelNames(data?.models);
  const nameOf = shortModel;
  // What is happening right now, in one line, and whether a pick has to wait.
  const activity = modelActivity({
    control: fresh && visible ? data : null,
    manager: managed ? manager : null,
    label: nameOf,
    now: clock,
  });
  const activityLine =
    activity.line &&
    activityShown !== 'none' &&
    (activityShown === 'always' || activity.busy)
      ? activity.line
      : '';
  const operationTarget =
    data?.switchingModel || data?.queuedModel || data?.selectionResult?.model;
  const queue = data?.queue;
  const pauseSeconds =
    queue?.pauseInSeconds != null
      ? Math.max(0, Math.ceil(queue.pauseInSeconds))
      : null;
  const lastSelection = data?.selectionResult;
  const result =
    lastSelection &&
    (lastSelection.id === ownRequestId ||
      (clock - lastSelection.at >= 0 && clock - lastSelection.at < 3600))
      ? lastSelection
      : null;
  // The one line for what's serving (1.62 polish, Andrew Oct 19; pass 2: one line, the name
  // once): "Gemma 4 26B · Serving", its state in the glossary words, and Stop.
  const servingNames = (
    stopped ? [provider?.model || data?.currentModel || ''] : servingSet(data)
  )
    .filter(Boolean)
    .map(nameOf);
  // Plain words, no third status pill beside the header's and the readout's (DESIGN.md §4).
  // Glossary state words (Andrew, Oct 6): Serving · Loading · Switching · Stopped · Not earning.
  const stateWord = readoutPill
    ? readoutPill.text
    : !fresh
      ? 'Checking status'
      : operating
        ? operationTarget && !stopped && operationTarget !== data?.currentModel
          ? 'Switching'
          : 'Loading'
        : stopped
          ? 'Stopped'
          : provider?.status === 'unavailable'
            ? 'Not set up'
            : warmup?.status === 'ready'
              ? // The one Idle test (lib/glossary): no paid job in 10 min.
                (macStateFromPace(true, nowRate, recentPaidJobs) ?? 'Serving')
              : warmup?.status === 'warming'
                ? 'Loading'
                : paid
                  ? 'Serving'
                  : warmup
                    ? 'Not earning'
                    : 'Waiting for readiness';
  // Serving or Idle by the glossary's one test above; the one live status then says whether a
  // request is running (lib/live-status): the word, its dot and its hover.
  const status =
    (stateWord === 'Serving' || stateWord === 'Idle') && at != null
      ? liveStatus({ base: stateWord, working: serving, now: at })
      : null;
  return (
    <section
      className="manual-model-embedded manual-model-control"
      aria-label="Manual model controls"
    >
      <ActionRow
        label={
          !data ? (
            'Checking…'
          ) : (
            <>
              {servingNames.length
                ? servingNames.join(' + ')
                : 'No model running'}
              {' · '}
              {/* Green only for Serving (DESIGN.md §2 rule 7); amber when it needs you. */}
              <span
                role="status"
                className="std-state"
                data-tone={
                  stateWord === 'Serving'
                    ? 'good'
                    : stateWord === 'Not earning'
                      ? 'warn'
                      : undefined
                }
              >
                {/* Idle reads as the app's quiet words, in neutral (pass 3); while a request runs
                    it says that instead, with the same light as the Pulse tile (1.62.2). */}
                {status ? (
                  <StatusLight status={status} />
                ) : stateWord === 'Idle' ? (
                  'Waiting for paid jobs'
                ) : (
                  stateWord
                )}
              </span>
            </>
          )
        }
        // Stop Darkbloom, in every mode (1.59 review), asks first.
        action={provider?.status === 'running' ? 'Stop' : undefined}
        actionLabel="Stop Darkbloom"
        disabled={locked || !fresh || !provider?.canStop}
        onAction={() =>
          provider &&
          setStopConfirmation({
            action: 'provider-stop',
            expectedProvider: provider.version ?? '',
            requestId: crypto.randomUUID(),
          })
        }
      >
        {stopConfirmation && (
          <div
            className="notice provider-confirm"
            role="group"
            aria-label="Confirm stop"
          >
            <strong>Stop earning on this Mac?</strong>
            <p>
              Stops Darkbloom and pauses automatic switching. Active requests
              may be interrupted.
            </p>
            <div className="provider-actions">
              <Button
                variant="outline"
                disabled={locked || !fresh}
                onClick={() => send(stopConfirmation)}
              >
                Stop now
              </Button>
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => setStopConfirmation(null)}
              >
                Keep running
              </Button>
            </div>
          </div>
        )}
      </ActionRow>
      {activityLine && (
        <output
          className={`manager-status model-activity tone-${activity.tone}`}
          aria-live="polite"
        >
          <span className="manager-status-head">
            {activity.tone === 'working' ? (
              <LoaderCircle size={18} aria-hidden="true" className="spin" />
            ) : activity.tone === 'good' ? (
              <CircleCheck size={18} aria-hidden="true" />
            ) : (
              <CircleAlert size={18} aria-hidden="true" />
            )}
            <strong>{activityLine}</strong>
          </span>
        </output>
      )}
      {/* "Darkbloom needs setup" says how: the checklist on Earnings → Overview. The Models
          card says the same line in place of its controls (optimizer-control.tsx notSetUp). */}
      {fresh && provider?.status === 'unavailable' && (
        <p className="manual-model-intro manual-model-setup">
          Available once Darkbloom is set up. <SetupStepsLink />
        </p>
      )}
      {(() => {
        // A state line while something is happening or in the way of a switch.
        const live = uncertain
          ? 'Checking your request…'
          : fresh && activityShown !== 'none' && activity.busy && activity.hint
            ? activity.hint
            : blocker && fresh && !operating
              ? withoutCircularHint(blocker)
              : null;
        if (!live) return null;
        return (
          <p
            className={
              blocker && model && fresh && !operating
                ? 'manual-blocker'
                : 'footnote'
            }
          >
            {live}
          </p>
        );
      })()}
      {!locked &&
        fresh &&
        target?.loadBudget &&
        target.loadBudget.afterUnloadGB < target.loadBudget.requiredGB && (
          <p className="footnote manual-memory-shortfall">
            Memory: {num(target.loadBudget.afterUnloadGB, 1)} GB free ·{' '}
            {num(target.loadBudget.requiredGB, 1)} GB needed
          </p>
        )}
      {fresh && target?.cacheRecovery?.needed && !operating && (
        <div className="notice manual-cache-recovery" role="note">
          <strong>
            {target.cacheRecovery.canAttempt
              ? 'Cache cleanup before loading'
              : 'More memory is needed'}
          </strong>
          <p>
            {target.cacheRecovery.canAttempt
              ? 'BloomGauge tries one cache cleanup before it starts this model, then rechecks memory.'
              : target.cacheRecovery.detail}
          </p>
          {target.cacheRecovery.retryAt != null &&
            target.cacheRecovery.retryAt > clock && (
              <p>
                Cleanup retry in{' '}
                {Math.ceil((target.cacheRecovery.retryAt - clock) / 60)} min
              </p>
            )}
          <CacheRecoveryPermission
            authorization={provider?.cacheRecoveryAuthorization}
            remote={data?.remote}
            fresh={fresh}
            locked={busy || uncertain || operating}
            onRefresh={refreshStatus}
            onBusy={setPermissionBusy}
          />
        </div>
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
      {((loadError && !connectionError) ||
        actionError ||
        (!fresh && !loadError && data)) && (
        <p className="notice" role="alert">
          {actionError ||
            loadError ||
            'Waiting for fresh status…'}
        </p>
      )}
      {/* One Refresh status (DESIGN.md §4): it re-reads an unconfirmed request too
          (refreshStatus), and the status is read again every 2 s anyway. */}
      {uncertain && !busy && (
        <div className="provider-actions">
          <Button
            variant="outline"
            onClick={() => {
              if (retry.current) void send(retry.current);
            }}
          >
            Retry same request
          </Button>
        </div>
      )}
      {operating && fresh && (
        <div className="manual-model-status" role="status">
          <p>
            {withoutCircularHint(
              data?.selectionResult &&
                ['queued', 'working'].includes(data.selectionResult.status)
                ? data.selectionResult.detail
                : data?.detail,
            )}
          </p>
          {data?.queuedModel && !data.switching && queue && (
            <>
              <p>
                {!queue.fresh
                  ? 'Waiting for readings…'
                  : queue.activity === 'busy'
                    ? 'Finishing active requests'
                    : `${Math.floor(queue.idleSeconds)} / ${queue.requiredIdleSeconds}s idle`}
              </p>
              <progress
                max={queue.requiredIdleSeconds}
                value={
                  queue.fresh
                    ? Math.min(queue.idleSeconds, queue.requiredIdleSeconds)
                    : 0
                }
                aria-label="Idle time before switch"
              />
              {pauseSeconds !== null && (
                <p>
                  {pauseSeconds > 0
                    ? `Switch in ${Math.floor(pauseSeconds / 60)}:${String(pauseSeconds % 60).padStart(2, '0')} if still busy.`
                    : 'Checking before switching…'}
                </p>
              )}
              {data.memoryShort && !data.memoryOverride && (
                <>
                  <p className="footnote">
                    May not fit. Switch anyway to try; a failed load goes back.
                  </p>
                  <Button
                    variant="outline"
                    disabled={busy || uncertain}
                    onClick={() =>
                      send({
                        action: 'anyway',
                        requestId: data.requestId ?? '',
                      })
                    }
                  >
                    Switch anyway
                  </Button>
                </>
              )}
              {data.canCancel && (
                <Button
                  variant="outline"
                  disabled={busy || uncertain}
                  onClick={() =>
                    send({ action: 'cancel', requestId: data.requestId ?? '' })
                  }
                >
                  <X />
                  Cancel queued switch
                </Button>
              )}
            </>
          )}
        </div>
      )}
      {fresh &&
        !operating &&
        pickResultStillTrue(result, stopped ? [] : servingSet(data)) && (
          <p className="notice" role="status">
            <strong>
              {result.recovered
                ? `Went back to ${nameOf(result.model)}`
                : `Last attempt · ${nameOf(result.model)}`}
            </strong>
            <br />
            {withoutCircularHint(result.detail)}
          </p>
        )}
      {/* Polish 1.62: with a switch readout, its card above says what the switch is doing
          (rd-now), so this line shows only without one. */}
      {warmup && !readout && <ModelWarmup value={warmup} />}
      {fresh && (
        <ModelLines tracking={data?.readings} serving={servingSet(data)} />
      )}
      {children}
      <FoldRow
        className="manual-service-details"
        label="Model & service details"
        line="Memory, pre-warming, cache cleanup"
      >
        <p>
          {stopped ? 'Saved model' : 'Reported model'}:{' '}
          {shortModel(provider?.model || data?.currentModel || '') || 'Unknown'}
        </p>
        {target?.memoryGB != null && (
          <p>
            Memory: {num(target.memoryGB, 1)} GB model
            {target.loadBudget
              ? ` · ${num(target.loadBudget.requiredGB, 1)} GB needed · ${num(target.loadBudget.afterUnloadGB, 1)} GB free${stopped ? '' : ' after unloading'}`
              : ''}
          </p>
        )}
        {serviceNotes(data, stopped).map((note) => (
          <p key={note}>{note}</p>
        ))}
        {/* Only a command that didn't complete (a completed one is the state shown above);
            its words without a pointer back to this page (withoutCircularHint). */}
        {provider?.lastResult &&
          !['completed', 'working'].includes(provider.lastResult.status) && (
            <p>
              Last command · {provider.lastResult.status}:{' '}
              {withoutCircularHint(
                labelIds(
                  provider.lastResult.detail,
                  (data?.models ?? []).map((m) => m.id),
                ),
              )}
            </p>
          )}
        {!target?.cacheRecovery?.needed && (
          <CacheRecoveryPermission
            authorization={provider?.cacheRecoveryAuthorization}
            remote={data?.remote}
            fresh={fresh}
            locked={busy || uncertain || operating}
            onRefresh={refreshStatus}
            onBusy={setPermissionBusy}
          />
        )}
        <div className="provider-actions">
          <Button
            variant="ghost"
            disabled={busy || refreshBusy}
            onClick={refreshBoth}
          >
            <RefreshCw size={16} />
            Refresh status
          </Button>
          <button
            type="button"
            className="text-link"
            onClick={() => navigation.navigate('help#feedback')}
          >
            Help & feedback →
          </button>
        </div>
      </FoldRow>
    </section>
  );
}
