'use client';
import { StallRecovery } from './stall-recovery';
import { ThisMacActions } from './this-mac-actions';
import { SwitchReadoutCard } from './switch-readout';
import type { EarningsPulseData } from '@/lib/earnings-pulse';
import { KeepEarning, KeepModelLoaded, PauseOnBattery } from './optional-parts';
import { ManagerExplore } from './manager-explore';
import {
  observeModelResult,
  observeSupportCondition,
} from '@/lib/support-issues';
import {
  ResponseValidationError,
  startChartPolling,
} from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { labelIds, rememberModelNames } from '@/lib/model-label';
import {
  keepReadablePlan,
  readOptimizerResponse,
  savedPlanUnreadable,
} from '@/lib/optimizer-response';
import {
  consumeFeatureSetup,
  FEATURE_SETUP_EVENT,
} from '@/lib/feature-discovery-intent';
import {
  ANALYSIS_COMPARE_EVENT,
  consumeAnalysisCompare,
} from '@/lib/analysis-intent';
import { DAY_KEY, snapshotKey } from '@/lib/analysis-snapshot';
import { centsText } from '@/lib/model-pay';
import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { AppScreen, useAppNavigation } from './app-navigation';
import { AnalysisCompare } from './analysis-compare';
import { ModelSlots } from './model-slots';
import { SwitchRules } from './switch-rules';
import { OptimizerControl } from './optimizer-control';
import { DemandBaselines } from './demand-baselines';
import { ModelScores, usePayNow } from './model-scores';
import { usePayWindow } from '@/lib/pay-window-store';
import { DemandGlance } from './demand-glance';
import { ModelHead } from './analysis-model';
import { NetworkView } from './network-tab';
import { WhenItPays } from './analysis-demand';
import { FoldCard, LazyFold } from './lazy-fold';
import {
  DemandAutoPanel,
  defaultDemandRules,
  planRules,
  type DemandAutoData,
  type DemandRules,
} from './demand-auto';
import { OptimizerPlan } from './optimizer-plan';
import { readPaidBuilds } from '@/lib/paid-builds';
import { NetworkNews } from './network-news';
import { modelsNotInCatalog } from '@/lib/network-news';
import { WhatsChanged, showWhatsChanged } from './whats-changed';
import { ActionRow, NavRow, StdCard, StdRows } from './std-rows';
import {
  AutopilotCard,
  AutopilotModelsNotice,
  useAutopilotView,
} from './autopilot-card';
import { WhatPaysNow } from './what-pays-now';
import { AccuracyCard } from './accuracy-card';
import { autopilotOwnsModels } from '@/lib/autopilot';
import {
  excursionsSetting,
  lastPause,
  readManager,
} from '@/lib/optimizer-manager';
import { readConfirmation } from '@/lib/optimizer-live';
import { Button } from '@/components/ui/button';
import { type Warmup } from './model-warmup';
import { recentPaidJobsOf } from '@/lib/my-macs';
import { sharedGet } from '@/lib/shared-get';
import {
  bounds,
  Choice,
  num,
  RangePicker,
  shortModel,
  TimeChart,
  type HistoryResponse,
  type Range,
} from './shared';

type Evidence = {
  hours?: number;
  usd?: number;
  jobs?: number;
  localJobs?: number;
  usdPerHour?: number;
  jobsPerHour?: number;
  tokensPerSecond?: number;
  busyPercent?: number;
  days?: number;
  blocks?: number;
  switchMinutes?: number;
  eligible?: boolean;
  tested?: boolean;
  bothWarmPercent?: number;
  perModel?: Record<string, { usd: number; jobs: number }>;
  timeSlots?: {
    weekend: boolean;
    hour: number;
    hours: number;
    usdPerHour: number;
  }[];
};
type Model = {
  id: string;
  name: string;
  available: boolean;
  reason?: string;
  downloaded: boolean;
  downloadable?: boolean;
  needsTrial?: boolean;
  memoryGB?: number;
  selected: boolean;
  current: boolean;
  evidence: Evidence;
  demand?: {
    active: number;
    queued: number;
    warm: number;
    pressure: number;
    samples: number;
  };
  liveDemand?: { active: number; queued: number; warm: number };
  loadBudget?: {
    afterUnloadGB: number;
    requiredGB: number;
    reserveGB: number;
  } | null;
};
type Optimizer = {
  reporting?: import('@/lib/pulse-run-status').MultiModelReporting;
  at: number;
  mode: string;
  status: string;
  detail: string;
  lastSwitchResult?: { at: number; outcome: string } | null;
  demandAuto?: DemandAutoData;
  stallRecovery?: unknown;
  resumeDemand?: {
    hasSavedPlan: boolean;
    available: boolean;
    currentModel?: string;
    selectedCount: number;
    availableCount?: number;
    reason?: string;
  };
  warmup?: Warmup;
  models: Model[];
  selected: string[];
  startedAt?: number;
  nextSwitchAt?: number;
  currentModel?: string;
  // Pairs this Mac served (a pick of two models), for Model history.
  pairResults?: { id: string; name: string; evidence: Evidence }[];
  requestedModel?: string;
  requestedKind?: string;
  memory?: {
    availableGB?: number;
    cachedFilesGB?: number;
    purgeableGB?: number;
    providerGB?: number;
    providerCacheGB?: number;
    automaticPurge?: boolean;
    cacheRecovery?: {
      status: string;
      detail: string;
      model?: string;
      at?: number;
      blocking?: boolean;
    };
  };
  busy: boolean;
  canManage: boolean;
  remote: boolean;
  controlVersion: string;
  controlError?: string;
  discoveryError?: string;
  discoveryAt: number;
  identityVerified: boolean;
  networkFresh: boolean;
  coverageStart?: number;
  coverageEnd?: number;
  events: {
    at: number;
    kind: string;
    model: string;
    detail: string;
    downtime: number;
  }[];
};
const stamp = (v?: number) =>
  v
    ? new Date(v * 1000).toLocaleString([], {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      })
    : '—';
const series = {
  demand: [
    {
      key: 'activeRequests',
      label: 'Active + queued requests',
      color: 'var(--c-a995ff)',
    },
  ],
  pressure: [
    {
      key: 'pressure',
      label: 'Load',
      color: 'var(--c-87b9ff)',
    },
  ],
  earnings: [
    {
      key: 'usdPerHour',
      label: 'This Mac · pay, ¢/h',
      color: 'var(--c-82efb5)',
    },
  ],
};

export function OptimizerTab({
  paused,
  connectionError = '',
  nowRate = null,
  pulse,
  serving = null,
}: {
  paused: boolean;
  connectionError?: string;
  /** This Mac's Now ¢/h (30 min; null: no live reading): Serving or Idle (macStateFromPace). */
  nowRate?: number | null;
  /** The Pulse's credit arrivals: after a switch succeeds, the first paid request plays on
   * the readout card's Earn light (SwitchReadoutCard). */
  pulse?: EarningsPulseData;
  /** The snapshot's provider.servingNow (a request in flight): Restart Darkbloom offers a Force restart. */
  serving?: unknown;
}) {
  const pageVisible = usePageVisible();
  const { mobile, visible, navigate, tab } = useAppNavigation();
  // Enrolled in Darkbloom Autopilot: Now leads with its notice (below).
  const [autopilot, setAutopilot] = useAutopilotView(
    pageVisible && tab === 'optimizer',
  );
  // Until the first Autopilot reading (or 3 s if it never comes) the tab shows a dash, so
  // an enrolled Mac never flashes the full tab for one poll.
  const [autopilotKnown, setAutopilotKnown] = useState(false);
  useEffect(() => {
    if (autopilot !== null) {
      setAutopilotKnown(true);
      return;
    }
    const timer = setTimeout(() => setAutopilotKnown(true), 3000);
    return () => clearTimeout(timer);
  }, [autopilot]);
  const [data, setData] = useState<Optimizer | null>(null),
    // Parts of the last response that were dropped as unreadable ("Couldn't read").
    [unreadable, setUnreadable] = useState<string[]>([]),
    [error, setError] = useState(''),
    [actionError, setActionError] = useState(''),
    [busy, setBusy] = useState(false);
  // The last reading, so a plan section this reading dropped keeps its last value.
  const lastData = useRef<Optimizer | null>(null);
  useEffect(() => {
    lastData.current = data;
  }, [data]);
  // Analysis reads this range on every view (1.62), every 30 s: 30 days, not all history, by default.
  const [range, setRange] = useState<Range>({ preset: '30d' }),
    [selected, setSelected] = useState<string[]>([]);
  const [autoRules, setAutoRules] = useState<DemandRules>(defaultDemandRules);
  const rangeKey = JSON.stringify(range);
  const [loadedRangeKey, setLoadedRangeKey] = useState<string | null>(null);
  const rangeMatches = rangeKey === loadedRangeKey;
  // 1.63: Analysis is one page; a model tapped there opens its own page (`chartModel`, '' for
  // none), which the history chart below reads.
  const [chartModel, setChartModel] = useState(''),
    [metric, setMetric] = useState<'earnings' | 'pressure'>('earnings'),
    [savedHistory, setSavedHistory] = useState<{
      key: string;
      data: HistoryResponse | null;
      error: string;
    } | null>(null);
  const historyKey = JSON.stringify([range, chartModel]);
  const history = savedHistory?.key === historyKey ? savedHistory.data : null;
  const chartError = savedHistory?.key === historyKey ? savedHistory.error : '';
  // A model's Over time in cents an hour, as everywhere on Analysis (1.63).
  const historyCents = useMemo(
    () =>
      (history?.samples ?? []).map((p) => {
        // The history endpoint adds each model's pay to the shared point type.
        const usd = (p as { usdPerHour?: unknown }).usdPerHour;
        return { ...p, usdPerHour: typeof usd === 'number' ? usd * 100 : null };
      }),
    [history],
  );
  const initialized = useRef(false);
  const serverPlan = useRef('');
  const actionPending = useRef(false);
  const updateEpoch = useRef(0);
  const [compareFocus, setCompareFocus] = useState<{
    model: string | null;
    seq: number;
  } | null>(null);
  // Another screen asked for the best model at each load, on a model (lib/analysis-intent.ts):
  // it is a block of Best model.
  useEffect(() => {
    const open = () => {
      const request = consumeAnalysisCompare();
      if (!request) return;
      setChartModel('');
      setCompareFocus((old) => ({
        model: request.model,
        seq: (old?.seq ?? 0) + 1,
      }));
    };
    window.addEventListener(ANALYSIS_COMPARE_EVENT, open);
    open();
    return () => window.removeEventListener(ANALYSIS_COMPARE_EVENT, open);
  }, []);
  const [refreshRevision, setRefreshRevision] = useState(0);
  // Pay now for every model: the Models table, Over time and a model's page read the same readings.
  // Over time has its own window under the chart (1 d, 3 d, 7 d, 30 d, Andrew Oct 22), the same one
  // Overview shows; the Period above sets the table's You column and the rest of the page.
  const [payWindow, setPayWindow] = usePayWindow();
  // Models and Network share the Model menu, the Period and these readings (1.63).
  const analysisShown = visible('history') || visible('network');
  // A model's page has no Over time chart of this kind: a longer window is not read for it.
  const pay = usePayNow(analysisShown, paused, chartModel ? '1d' : payWindow);
  // The Model dropdown (Andrew, Oct 19: All models by default, one model only when picked).
  const modelChoices = [
    ...new Set([
      ...pay.rank.map((r) => r.id),
      ...(data?.models ?? []).map((m) => m.id),
      ...(chartModel ? [chartModel] : []),
    ]),
  ];
  const nowShown = visible('now');
  // This Mac's paid jobs in the last 10 min, from its own summary (the count My Macs read):
  // with Now ¢/h, the one Serving vs Idle test (lib/glossary macStateFromPace), so Control › Now
  // never says Serving while they say Idle. Null: unknown.
  const [recentPaidJobs, setRecentPaidJobs] = useState<number | null>(null);
  useEffect(() => {
    if (!pageVisible || tab !== 'optimizer' || !nowShown) return;
    return startChartPolling({
      load: async (signal) =>
        recentPaidJobsOf(
          await sharedGet('/api/machines/summary?hours=1', 15000, signal),
        ),
      onValue: setRecentPaidJobs,
      onError: () => setRecentPaidJobs(null),
      intervalMs: 20000,
      repeat: !paused,
    });
  }, [pageVisible, tab, nowShown, paused]);
  const analyticsVisible =
    analysisShown ||
    visible('diagnostics') ||
    // Now: the Manager card and the model controls read the home and pin from this response.
    visible('now');
  // The range this response covers (lib/analysis-snapshot.ts): the picked range on Analysis,
  // where every view reads it, else the last day.
  const snapshotRange = snapshotKey({
    analysis: analysisShown,
    rangeKey,
  });
  const dayOnly = snapshotRange === DAY_KEY;
  const planDirty = useRef(false);
  function showPlan() {
    requestAnimationFrame(() =>
      document
        .getElementById('optimizer-plan')
        ?.scrollIntoView({ block: 'start', behavior: 'smooth' }),
    );
  }
  useEffect(() => {
    const reveal = () => {
      if (consumeFeatureSetup()) showPlan();
    };
    window.addEventListener(FEATURE_SETUP_EVENT, reveal);
    reveal();
    return () => window.removeEventListener(FEATURE_SETUP_EVENT, reveal);
  }, []);
  useEffect(() => {
    if (!pageVisible || tab !== 'optimizer' || !analyticsVisible) return;
    return startChartPolling({
      issueContext: 'models',
      load: async (signal) => {
        const epoch = updateEpoch.current;
        const { start, end } = bounds(dayOnly ? { preset: '24h' } : range);
        const res = await fetch(`/api/optimizer?from=${start}&to=${end}`, {
          cache: 'no-store',
          signal,
        });
        if (!res.ok)
          throw Error(
            'The Manager is unavailable. Check that BloomGauge is running.',
          );
        const read = readOptimizerResponse<Optimizer>(await res.json());
        if (!read)
          throw new ResponseValidationError(
            'optimizer',
            'The Manager reply was incomplete. Retrying; saved readings stay.',
          );
        return { ...read, epoch };
      },
      onValue: ({ value: reading, unreadable, reportable, epoch }) => {
        if (epoch !== updateEpoch.current || actionPending.current) return;
        const value = keepReadablePlan(reading, unreadable, lastData.current);
        // Darkbloom's model names: one name per model on every screen (lib/model-label.ts).
        rememberModelNames(value.models);
        observeModelResult(value.lastSwitchResult, value.demandAuto?.runs);
        // A dropped part counts as a validation issue once it persists (60 s);
        // dropped history rows are only named.
        observeSupportCondition(
          'validation',
          'models',
          reportable,
          Date.now(),
          'optimizer',
        );
        setUnreadable(unreadable);
        setData(value);
        setLoadedRangeKey(snapshotRange);
        setError('');
        const plan = JSON.stringify([
          value.mode,
          value.selected,
          value.demandAuto?.savedPolicy ?? value.demandAuto?.policy,
        ]);
        if (
          plan !== serverPlan.current &&
          !planDirty.current &&
          (value.mode !== 'observe' || value.selected.length)
        ) {
          if (value.selected.length) setSelected(value.selected);
          if (value.demandAuto)
            setAutoRules(
              planRules(
                value.demandAuto.savedPolicy ?? value.demandAuto.policy,
              ),
            );
        }
        serverPlan.current = plan;
        if (
          !initialized.current &&
          (value.selected.length || value.models.length)
        ) {
          const available = value.models.filter((m) => m.available);
          const preferred = value.selected.length
            ? value.selected
            : available.map((m) => m.id);
          setSelected(
            value.selected.length
              ? [...value.selected]
              : [...new Set([value.currentModel, ...preferred])]
                  .filter((id): id is string => !!id)
                  .slice(0, 16),
          );
          if (value.demandAuto)
            setAutoRules(
              planRules(
                value.demandAuto.savedPolicy ?? value.demandAuto.policy,
              ),
            );
          initialized.current = true;
        }
      },
      onError: (error) => {
        if (!actionPending.current) setError(error.message);
      },
      intervalMs: 30000,
    });
  }, [snapshotRange, pageVisible, tab, analyticsVisible, refreshRevision]);
  useEffect(() => {
    if (
      !pageVisible ||
      tab !== 'optimizer' ||
      !visible('history') ||
      !chartModel ||
      (paused && history)
    )
      return;
    return startChartPolling({
      load: async (signal) => {
        const { start, end } = bounds(range);
        const res = await fetch(
          `/api/optimizer/history?from=${start}&to=${end}&model=${encodeURIComponent(chartModel)}`,
          { cache: 'no-store', signal },
        );
        if (!res.ok)
          throw Error(
            'Model history could not be loaded. Saved readings may be out of date.',
          );
        const value = (await res.json()) as HistoryResponse;
        if (!value || !Array.isArray(value.samples))
          throw Error('Model history is unavailable.');
        return value;
      },
      onValue: (value) =>
        setSavedHistory({ key: historyKey, data: value, error: '' }),
      onError: (error) =>
        setSavedHistory((old) => ({
          key: historyKey,
          data: old?.key === historyKey ? old.data : null,
          error: error.message,
        })),
      intervalMs: 30000,
      repeat: !paused,
    });
  }, [paused, historyKey, mobile, visible('history'), pageVisible, tab]);
  const manager = readManager(data?.demandAuto?.manager);
  const savedPolicy = (data?.demandAuto?.savedPolicy ??
    data?.demandAuto?.policy) as Record<string, unknown> | undefined;
  const excursions = excursionsSetting(savedPolicy);
  const savedRules = data?.demandAuto
    ? planRules(data.demandAuto.savedPolicy ?? data.demandAuto.policy)
    : null;
  // Before a first plan is saved, the On switch uses the current model plus every available one.
  const savedSelection = !data
    ? []
    : data.selected.length
      ? data.selected
      : [
          ...new Set([
            data.currentModel,
            ...data.models.filter((m) => m.available).map((m) => m.id),
          ]),
        ]
          .filter((id): id is string => !!id)
          .slice(0, 16);
  planDirty.current =
    !!data &&
    (selected.length !== savedSelection.length ||
      selected.some((id) => !savedSelection.includes(id)) ||
      (!!savedRules &&
        JSON.stringify(autoRules) !== JSON.stringify(savedRules)));
  // Saving while the saved plan can't be read could replace it with something else.
  const planUnreadable = savedPlanUnreadable(unreadable);
  const planEditable =
    !!data?.canManage &&
    !data.busy &&
    !data.requestedModel &&
    !planUnreadable &&
    (data.mode === 'observe' || data.mode === 'demand');
  const planLockedReason = !data
    ? ''
    : !data.canManage
      ? 'Change the plan on your Mac or your private phone link.'
      : data.busy || data.requestedModel
        ? 'A model change is in progress; edit when it finishes.'
        : planUnreadable
          ? 'Your saved plan couldn’t be read; edit once it loads.'
          : '';
  function discardPlan() {
    if (!data) return;
    planDirty.current = false;
    setSelected(savedSelection);
    if (savedRules) setAutoRules(savedRules);
  }
  async function savePlan() {
    if (actionPending.current || !data) return;
    actionPending.current = true;
    updateEpoch.current += 1;
    setBusy(true);
    setActionError('');
    try {
      const res = await fetch('/api/optimizer', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify({
          action: 'update-plan',
          models: selected,
          // Switching on evidence has its own switch (setPolicy); the plan never changes it.
          demandPolicy: { ...autoRules, managerExcursions: undefined },
          expectedControl: data.controlVersion,
        }),
      });
      const reply = (await res.json()) as Optimizer & { error?: string };
      if (!res.ok) throw Error(reply.error || 'Could not save the plan.');
      const read = readOptimizerResponse<Optimizer>(reply),
        value = read?.value;
      if (!value)
        throw Error(
          'The request response was incomplete. Check the live Manager status before retrying.',
        );
      planDirty.current = false;
      setData((previous) =>
        previous
          ? {
              ...previous,
              selected: value.selected,
              demandAuto: keepReadablePlan(
                value,
                read?.unreadable ?? [],
                previous,
              ).demandAuto,
              controlVersion: value.controlVersion,
              status: value.status,
              detail: value.detail,
            }
          : value,
      );
      setRefreshRevision((n) => n + 1);
    } catch (e) {
      setActionError(
        e instanceof Error && e.name !== 'TimeoutError'
          ? e.message
          : 'The request could not be confirmed. Check the live Manager status before retrying.',
      );
    } finally {
      updateEpoch.current += 1;
      actionPending.current = false;
      setBusy(false);
    }
  }
  const comparisonModels = (data?.models ?? []).map((model) =>
    rangeMatches
      ? model
      : {
          ...model,
          evidence: {} as Evidence,
          demand: undefined,
        },
  );
  const historyModels = [
    ...comparisonModels,
    ...(data?.pairResults ?? []).map((pair) =>
      rangeMatches ? pair : { ...pair, evidence: {} as Evidence },
    ),
  ];
  const chosen = historyModels.find((m) => m.id === chartModel);
  // Best model's You column: this Mac's pay by model in the picked period.
  const ownPay = Object.fromEntries(
    comparisonModels.map((m) => [
      m.id,
      {
        usd: m.evidence.usdPerHour ?? null,
        hours: m.evidence.hours ?? 0,
        firm: !!m.evidence.eligible,
      },
    ]),
  );
  // Models the provider offers that Darkbloom's catalog no longer lists get no
  // network work; show them (dimmed) so the model list matches the provider.
  const offeredNotDownloaded = Array.isArray(
    data?.reporting?.offeredNotDownloaded,
  )
    ? data.reporting.offeredNotDownloaded.filter(
        (id): id is string => typeof id === 'string' && id.length > 0,
      )
    : [];
  const offeredNotInCatalog = modelsNotInCatalog(
    data?.reporting?.models,
    data?.models,
  );
  const planModels = [
    ...(data?.models ?? []),
    ...offeredNotInCatalog.map((id) => ({
      id,
      name: id,
      available: false,
      reason: 'Offered by your provider but not in Darkbloom’s catalog',
    })),
  ];
  const running = !!data && data.mode !== 'observe';
  const budgets = (data?.models ?? [])
    .filter((m) => selected.includes(m.id) && m.loadBudget)
    .map((m) => m.loadBudget!);
  // A failed cleanup is a blocker only while the server says it still blocks: with the Mac
  // permission on again, an old "needs authorization" failure is stale (Oct 24).
  const cleanup = data?.memory?.cacheRecovery;
  const failedCleanup =
    cleanup?.status === 'failed' && cleanup.blocking !== false ? cleanup : null;
  // A failure is shown once, as the blocker above, or not at all when stale.
  const cleanupNote = cleanup?.status === 'failed' ? null : cleanup?.detail;
  // 1.63: one Model menu and one Period for Models (the You column, Best model at
  // each load on Your Mac, Over time, a model's page, When it pays), all models unless one is
  // picked.
  const analysisBar = (
    <div className="analysis-range">
      <span aria-hidden="true">Model</span>
      <Choice
        value={chartModel || 'all'}
        label="Analysis model"
        onChange={(v) => setChartModel(v === 'all' ? '' : v)}
        options={[
          { value: 'all', label: 'All models' },
          ...modelChoices.map((id) => ({ value: id, label: pay.label(id) })),
        ]}
      />
      <span aria-hidden="true">Period</span>
      <RangePicker
        value={range}
        onChange={setRange}
        label="Analysis period"
        presets={['24h', '7d', '30d', '90d', 'all', 'custom']}
      />
    </div>
  );
  // Analysis (1.63): also under Autopilot, which owns the model controls but not the numbers.
  // Keyed because it is the first child of the Control layout and the second of the Autopilot
  // one: unkeyed, React unmounts it and mounts it again each time the polled enrolled flag
  // flips, and every card in it (Network's Demand over time too) forgets its period, metric
  // and model picks.
  const analysis = (
    <Fragment key="analysis">
      <AppScreen name="history">
        <div className="analysis-stack">
          {error && (
            <p className="notice" role="status">
              Model comparisons are delayed.{' '}
              {rangeMatches
                ? 'Shown values are the last confirmed readings.'
                : 'This period has not loaded yet.'}{' '}
              <button
                type="button"
                className="text-link"
                onClick={() => setRefreshRevision((n) => n + 1)}
              >
                Retry comparisons
              </button>
            </p>
          )}
          {analysisBar}
          {chartModel && (
            <ModelHead
              id={chartModel}
              name={pay.label(chartModel)}
              serving={!!pay.rank.find((r) => r.id === chartModel)?.serving}
              load={pay.loads.get(chartModel) ?? null}
              nowCents={
                pay.rank.find((r) => r.id === chartModel)?.score ?? null
              }
              source={pay.expected?.get(chartModel) ?? null}
              you={(() => {
                const own = ownPay[chartModel];
                return rangeMatches && own && own.hours > 0 && own.usd != null
                  ? { usd: own.usd, hours: own.hours, firm: own.firm }
                  : null;
              })()}
              enabled={visible('history')}
              paused={paused}
            />
          )}
          {/* Redesign pass 2 (spec §4 Models): the answer first, which model pays best now and
          its table; then the best model at each load, open (Andrew's Analysis goal, Oct 14);
          then every model's load over time. Ben Buschmann's credit sits on Overview's Expected pay by model. */}
          <ModelScores
            pay={pay}
            enabled={!chartModel && visible('history')}
            paused={paused}
            own={ownPay}
            ownReady={rangeMatches}
            win={payWindow}
            onWin={setPayWindow}
          >
            <section className="panel analysis-landing" hidden={!!chartModel}>
              <AnalysisCompare
                enabled={!chartModel && visible('history')}
                paused={paused}
                focus={compareFocus}
                range={range}
              />
            </section>
            {/* Load now, by model, moved here from Overview (Andrew, Oct 28), above Load over
            time. */}
            {!chartModel && visible('history') && (
              <DemandGlance paused={paused} zonesOnly />
            )}
          </ModelScores>
          {/* A model's page: pay at each load (Your Mac or Macs like yours), its pay and load
          over the period, when it pays, then every period behind it, folded. */}
          {chartModel && (
            <>
              <section className="panel analysis-landing">
                <AnalysisCompare
                  enabled={visible('history')}
                  paused={paused}
                  only={chartModel}
                  range={range}
                />
              </section>
              <section className="panel analysis-over-time">
                <div className="panel-heading">
                  <div>
                    <h2>Over time on this Mac</h2>
                  </div>
                  <div
                    className="app-result-toggle analysis-metric"
                    role="group"
                    aria-label="Model history metric"
                  >
                    <button
                      type="button"
                      aria-pressed={metric === 'earnings'}
                      onClick={() => setMetric('earnings')}
                    >
                      Pay
                    </button>
                    <button
                      type="button"
                      aria-pressed={metric === 'pressure'}
                      onClick={() => setMetric('pressure')}
                    >
                      Load
                    </button>
                  </div>
                </div>
                <TimeChart
                  data={
                    metric === 'earnings'
                      ? historyCents
                      : (history?.samples ?? [])
                  }
                  series={series[metric]}
                  unit={metric === 'earnings' ? '¢/h' : ''}
                  height={240}
                />
                <p className="footnote">
                  {chartError ||
                    (history?.coverageStart
                      ? `Recorded since ${stamp(history.coverageStart)}.`
                      : 'Per-model history begins with this update.')}{' '}
                  Pay counts settled credits for whole minutes serving.
                </p>
              </section>
            </>
          )}
          {/* When it pays you: this Mac's pay by time of day, for every model or the one picked,
          in the page's period (moved from Network, folded; network#when-it-pays opens it). */}
          <FoldCard label="This Mac's pay by time of day">
            <LazyFold
              id="when-it-pays"
              label="When it pays you"
              line={`This Mac’s pay by time of day, ${chartModel ? pay.label(chartModel) : 'all models'}`}
            >
              <WhenItPays
                slots={
                  chartModel
                    ? [chosen?.evidence.timeSlots ?? []]
                    : comparisonModels.map((m) => m.evidence.timeSlots ?? [])
                }
                model={chartModel ? pay.label(chartModel) : null}
                period={
                  range.preset === 'all'
                    ? 'all history'
                    : range.preset === 'custom'
                      ? 'custom dates'
                      : `last ${range.preset}`
                }
                ready={rangeMatches}
              />
            </LazyFold>
            {chartModel && (
              <LazyFold
                label="Every period on this Mac"
                line="The paid periods behind these numbers"
              >
                <DemandBaselines
                  range={range}
                  paused={paused}
                  enabled={visible('history')}
                  auto={data?.demandAuto}
                  model={chartModel}
                  onModel={setChartModel}
                  fixed
                />
              </LazyFold>
            )}
          </FoldCard>
        </div>
      </AppScreen>
      {/* Analysis › Network (redesign pass 2): the network only (network-tab.tsx). Is demand
      reaching your Mac? is on Activity, Decision details on Diagnostics, When it pays you on
      Models above. */}
      <NetworkView
        paused={paused}
        model={chartModel}
        serving={pay.rank.find((r) => r.serving)?.id ?? null}
        hosting={pay.hosting}
        news={
          <NetworkNews
            offeredNotInCatalog={offeredNotInCatalog}
            names={
              data
                ? Object.fromEntries(data.models.map((m) => [m.id, m.name]))
                : undefined
            }
          />
        }
      />
    </Fragment>
  );
  // The models Darkbloom offers, when it offers a set: a notice in the Models card on Now.
  const providerNotice = data?.reporting && (
    <div className="notice" role="status">
      <strong>
        Your provider offers {data.reporting.models.length} models ·{' '}
        {data.reporting.counting ? 'counting' : 'counting paused'}
      </strong>
      <p>{data.reporting.detail}</p>
      {/* Said in the notice (the Models card keeps its one ⓘ for the mode). */}
      <p>
        BloomGauge counts while any model the network sends this Mac work for is
        loaded; each new set starts a new segment, so sets never mix. While
        counting is paused, Now ¢/h and the traffic meter wait; balance, credits
        and hourly totals keep updating.
      </p>
      {offeredNotInCatalog.length > 0 && (
        <p>
          {offeredNotInCatalog.join(', ')}{' '}
          {offeredNotInCatalog.length === 1 ? 'is' : 'are'} no longer in
          Darkbloom’s catalog, so the network won’t send{' '}
          {offeredNotInCatalog.length === 1 ? 'it' : 'them'} work while{' '}
          {offeredNotInCatalog.length === 1 ? 'it’s' : 'they’re'} out.
        </p>
      )}
      {offeredNotDownloaded.length > 0 && (
        <p>
          {offeredNotDownloaded.join(', ')}{' '}
          {offeredNotDownloaded.length === 1 ? 'is' : 'are'} no longer
          downloaded, but Darkbloom keeps offering{' '}
          {offeredNotDownloaded.length === 1 ? 'it' : 'them'}. Restart Darkbloom
          to stop offering removed models.
        </p>
      )}
      <p>
        The Manager runs one model, or a pair without Gemma, so it leaves this
        set to Darkbloom. To let it run, pick one model above, then turn the
        Manager on.
      </p>
    </div>
  );
  if (!autopilotKnown)
    return (
      <div className="optimizer-view" aria-busy="true">
        <p className="muted">—</p>
      </div>
    );
  // Enrolled in Darkbloom Autopilot (Andrew, Oct 29): the same Control layout, so Manager
  // Switching Rules opens and the Models card's Manual and Manager stay one tap away. Now
  // leads with the Autopilot notice (floor, Turn off) and What pays now.
  const enrolled = autopilotOwnsModels(autopilot);
  return (
    <div
      className={enrolled ? 'optimizer-view autopilot-owns-models' : 'optimizer-view'}
    >
      {analysis}
      <AppScreen name="rule">
        {/* No link row under the rules (DESIGN.md §4): Now is the tab beside this one, and
            its Go to card (#manage) has Manager history. */}
        <SwitchRules
          paused={paused || !visible('rule')}
          autopilot={enrolled}
        />
      </AppScreen>
      <AppScreen name="now">
        <WhatsChanged />
        {/* 1.61: the switch readout, right after What's changed (that shows only after an update
            and stays first: lib/whats-changed.test.mjs): six lights from Check to Earn. */}
        <SwitchReadoutCard pulse={pulse} />
        {/* 1.62 polish (Andrew, Oct 19): a real problem right under the status, only while
            it applies; then Models, the Manager (in Manager mode), Settings, This Mac and Go to,
            each one card of the standard rows (std-rows.tsx). */}
        {data && !error && unreadable.length > 0 && (
          <p className="notice" role="status">
            Couldn’t read {unreadable.join(', ')}.
          </p>
        )}
        {data && (
          <StallRecovery
            value={data.stallRecovery}
            events={data.events}
            now={data.at}
            manager={data.mode === 'demand'}
          />
        )}
        {failedCleanup && (
          <div className="notice optimizer-switch-warning" role="status">
            <strong>Last switch hit a cache-cleanup blocker.</strong>
            <p>
              {failedCleanup.model
                ? `${shortModel(failedCleanup.model)} · `
                : ''}
              {stamp(failedCleanup.at)}. {failedCleanup.detail}
            </p>
            <p>
              {running
                ? 'Switching is on again; this can recur until Mac setup is done.'
                : 'BloomGauge restores the previous model and stays on.'}
            </p>
            {mobile && (
              <button
                className="text-link"
                type="button"
                onClick={() => navigate('diagnostics')}
              >
                Open log & Mac setup →
              </button>
            )}
          </div>
        )}
        {enrolled ? (
          <>
            <AutopilotModelsNotice view={autopilot!} onView={setAutopilot} />
            <WhatPaysNow
              enabled={tab === 'optimizer' && pageVisible && visible('now')}
              paused={paused}
            />
          </>
        ) : (
          <AutopilotCard />
        )}
        <OptimizerControl
          connectionError={connectionError}
          nowRate={nowRate}
          recentPaidJobs={recentPaidJobs}
          serving={serving}
          at={pulse?.at}
          onSettings={showPlan}
          onOpenRules={() => navigate('rule')}
          onChanged={() => setRefreshRevision((n) => n + 1)}
          manager={manager}
          confirmation={readConfirmation(data?.demandAuto?.confirmation)}
          lastPause={lastPause(data?.events)}
          more={
            <>
              {/* Darkbloom's max_model_slots: only with two or more models and Autopilot off. */}
              <ModelSlots />
              {providerNotice}
            </>
          }
          plan={
            !data ? (
              <p className="footnote">
                {error ? 'Reconnecting · saved settings unchanged.' : '—'}
              </p>
            ) : (
              <>
                {actionError && (
                  <p className="notice" role="alert">
                    {actionError}
                  </p>
                )}
                {error && (
                  <p className="notice" role="status">
                    Reconnecting · saved plan unchanged.
                  </p>
                )}
                <OptimizerPlan
                  on={data.mode === 'demand'}
                  excursions={excursions}
                  models={planModels}
                  currentModel={data.currentModel}
                  selected={selected}
                  onSelected={setSelected}
                  rules={autoRules}
                  onRules={setAutoRules}
                  savedSelected={savedSelection}
                  savedRules={savedRules ?? undefined}
                  onSave={savePlan}
                  onDiscard={discardPlan}
                  editable={planEditable}
                  lockedReason={planLockedReason}
                  busy={busy}
                  paidBuilds={readPaidBuilds(
                    (data as unknown as Record<string, unknown>).paidBuilds,
                  )}
                />
              </>
            )
          }
        />
        {/* BloomGauge's own score for Macs like this one (Andrew, Oct 30). */}
        <AccuracyCard active={tab === 'optimizer' && pageVisible} />
        <StdCard title="Settings" className="control-settings">
          <StdRows>
            {KeepEarning && <KeepEarning />}
            {KeepModelLoaded && <KeepModelLoaded />}
            {PauseOnBattery && <PauseOnBattery />}
            <ManagerExplore />
          </StdRows>
        </StdCard>
        {/* Restart BloomGauge, Restart Darkbloom and Test my Mac (1.60), as one card. */}
        {data && <ThisMacActions serving={serving} />}
        {/* What used to be links under the mode card and the More row: one Go to card. #manage:
            the old Models hub's links (lib/legacy-screens.ts 'optimizer-tools'). Rules is the
            tab beside Now, so it isn't repeated here (Oct 30 pass). */}
        <StdCard title="Go to" id="manage" className="control-go-to">
          <StdRows>
            <NavRow
              label="Manager history"
              line="Every switch and why"
              onClick={() => navigate('diagnostics')}
            />
            <NavRow
              label="What’s new"
              line="Changes in this version"
              onClick={showWhatsChanged}
            />
          </StdRows>
        </StdCard>
        {/* Notifications are app-wide: More › Settings has them (pass 2, DESIGN.md §4), and
            now#notifications opens them there (lib/legacy-screens.ts). */}
      </AppScreen>
      {/* More › Diagnostics (redesign pass 2, spec §4): what the Manager did, then why
          (#decision-details, closed until asked), then Memory & cache and cache cleanup. */}
      <AppScreen name="diagnostics">
        <div className="analysis-stack">
          <StdCard
            title="Manager history"
            id="manager-history"
            className="manager-history"
          >
            {data?.events.length ? (
              <ol className="optimizer-events">
                {data.events.map((event, i) => (
                  <li key={`${event.at}-${i}`}>
                    <time>{stamp(event.at)}</time>
                    <span>
                      {/* Raw ids in Python's lines ("Loading <id>", older backends) read
                          as model names (Andrew, Oct 6). */}
                      {labelIds(event.detail, [
                        event.model,
                        ...data.models.map((m) => m.id),
                      ])}
                    </span>
                    {event.downtime > 0 && (
                      <small>{num(event.downtime, 0)}s switching</small>
                    )}
                  </li>
                ))}
              </ol>
            ) : (
              <p className="card-answer">
                Nothing yet. Each switch the Manager makes, and why, shows here.
              </p>
            )}
            {/* The "stays on" half is about the Manager, so only while it is on (pass 3). */}
            <p className="card-note">
              History belongs to this Mac and account.
              {data?.mode === 'demand' &&
                ' A model you start yourself becomes your pick; the Manager stays on.'}
            </p>
          </StdCard>
          <FoldCard label="Decision details">
            <LazyFold
              id="decision-details"
              label="Decision details"
              line="What the Manager compares before it switches"
            >
              {error && (
                <p className="notice" role="status">
                  Decision details are delayed.
                </p>
              )}
              <DemandAutoPanel data={data?.demandAuto} stale={!!error} />
            </LazyFold>
          </FoldCard>
          <StdCard title="Memory & cache" className="optimizer-memory">
            <dl className="stat-row">
              <div>
                <dt>Available now</dt>
                <dd>{num(data?.memory?.availableGB, 1)} GB</dd>
                <dd>Free + inactive pages</dd>
              </div>
              <div>
                <dt>File cache</dt>
                <dd>{num(data?.memory?.cachedFilesGB, 1)} GB</dd>
                <dd>Overlaps what can be freed</dd>
              </div>
              <div>
                <dt>After unloading</dt>
                <dd>{num(budgets[0]?.afterUnloadGB, 1)} GB</dd>
                <dd>≈ available once the model stops</dd>
              </div>
              <div>
                <dt>Largest model needs</dt>
                <dd>
                  {budgets.length
                    ? num(Math.max(...budgets.map((b) => b.requiredGB)), 1)
                    : '—'}{' '}
                  GB
                </dd>
                <dd>Weights, loading room and macOS</dd>
              </div>
            </dl>
            <p className="card-note">
              The Manager waits when a model can’t fit. Darkbloom makes the
              final memory check, and its own reserve may be stricter.
            </p>
          </StdCard>
          <StdCard title="Cache cleanup" className="cache-cleanup">
            {failedCleanup && (
              <p className="notice cleanup-failed" role="status">
                Last attempt, {stamp(failedCleanup.at)}: {failedCleanup.detail}
              </p>
            )}
            <p className="card-note">
              When file cache blocks a new model from loading, BloomGauge clears
              the macOS cache and tries again, at most once every ten minutes.
              It needs a one-time approval on the Mac: Enable cache cleanup in
              Model &amp; service details on Control → Now.
            </p>
            {cleanupNote && (
              <p className="card-note" role="status">
                {cleanupNote}
              </p>
            )}
            <StdRows foot>
              <ActionRow
                label="Model controls"
                line="The current permission and memory check"
                action="Open"
                actionLabel="Open model controls"
                disabled={!data?.canManage || data?.remote}
                onAction={() => navigate('now#controls')}
              />
            </StdRows>
          </StdCard>
        </div>
      </AppScreen>
    </div>
  );
}
