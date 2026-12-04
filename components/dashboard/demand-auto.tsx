'use client';
import { timesUsual } from '@/lib/glossary';
import { useState } from 'react';
import { ConfirmationProgress } from './optimizer-confirmation';
import type { OptimizerConfirmation } from '@/lib/optimizer-live';
import { comparisonOrder } from '@/lib/optimizer-comparison';
import type {
  ConditionalBaseline,
  DecisionExecution,
} from '@/lib/optimizer-response';
import { Choice, money, num, shortModel, age, plural } from './shared';
import { useAppNavigation } from './app-navigation';
import { InfoTip } from './info-tip';
import { snap, tuningRanges, type TunedKey } from '@/lib/optimizer-tuning';
import { EXCURSIONS_PER_DAY, excursionsInDay } from '@/lib/optimizer-manager';
import { centsText } from '@/lib/model-pay';
import { factsLine, readModelFacts } from '@/lib/network-demand';
import { FoldRow, StdRows } from './std-rows';

/** Pay per hour in cents (redesign pass 2: every rate reads ¢/h); totals stay $. */
const perHour = (usd: number | null | undefined) =>
  usd == null || !Number.isFinite(usd) ? '—' : `${centsText(usd * 100)}/h`;

/** The Manager's limits (native/demand_optimizer.py POLICY). */
export type DemandRules = {
  minRunMinutes: number;
  confirmationMinutes: number;
  maxSwitchesPerDay: number;
  maxDowntimeMinutes: number;
  memoryHeadroomGB: number;
  /** Always 1, the Manager (kept one release for older phones). Absent on older backends. */
  managerStrategy?: number;
  /** 1: the manager may make evidence-armed excursions. Absent until the backend supports it. */
  managerExcursions?: number;
};
export const defaultDemandRules: DemandRules = {
  minRunMinutes: 30,
  confirmationMinutes: 5,
  maxSwitchesPerDay: 12,
  maxDowntimeMinutes: 30,
  memoryHeadroomGB: 1,
};
const ruleKeys = [
  'minRunMinutes',
  'confirmationMinutes',
  'maxSwitchesPerDay',
  'maxDowntimeMinutes',
  'memoryHeadroomGB',
  'managerExcursions',
] as const;
/**
 * The plan's rules from a saved or effective policy: only the Manager's keys. Keys retired
 * in beta 58 (protectUsdPerHour, learningMinutesPerDay, trial timings…) that an older
 * backend sends are dropped, so they are never shown, compared or sent back.
 */
export function planRules(
  policy?: Record<string, unknown> | null,
): DemandRules {
  const rules: DemandRules = { ...defaultDemandRules };
  for (const key of ruleKeys) {
    const value = policy?.[key];
    if (typeof value === 'number' && Number.isFinite(value)) rules[key] = value;
  }
  // managerStrategy is never sent back: 58 has only the Manager, and a 57 Mac (My Macs) keeps
  // the strategy its owner chose there instead of being switched by a Save here.
  return rules;
}
type Estimate = {
  rate: number;
  lower: number;
  upper: number;
  hours: number;
  evidenceHours?: number;
  days: number;
  scope: string;
  demandMatched?: boolean;
  recent?: boolean;
  recentGuardRate?: number;
  forecastUsable?: boolean;
  confidence?: string;
  historyReason?: string;
  asOf?: number;
};
type Opportunity = {
  model: string;
  selected: boolean;
  current: boolean;
  eligible: boolean;
  reason?: string | null;
  estimate?: Estimate | null;
  signal: {
    status?: string;
    load?: number | null;
    pressure?: number | null;
    loadRatio?: number | null;
    pressureRatio?: number | null;
  };
  sustained?: { qualified?: boolean; pressure?: number | null };
  failureCooldownUntil?: number | null;
  netGainUsd?: number | null;
  paybackMinutes?: number | null;
  switchCostUsd?: number | null;
  outboundSeconds: number;
  returnSeconds: number;
  costScope: string;
  timingSamples?: number;
  extraMemoryGB: number;
  loadBudget?: {
    afterUnloadGB: number;
    requiredGB: number;
    reclaimableGB?: number;
  } | null;
  conditional?: ConditionalBaseline | null;
  /** 1.64: the model's last day across Darkbloom (native network_supply_demand.facts), read
   * with readModelFacts; absent on older backends and without a fresh reading. */
  darkbloom?: unknown;
};
export type DemandAutoData = {
  at: number;
  enabled: boolean;
  /** native/manager.py view(); read with readManager() (lib/optimizer-manager.ts). */
  manager?: unknown;
  currentModel?: string;
  target?: string | null;
  reason: string;
  policy: DemandRules;
  savedPolicy?: DemandRules;
  planningMinutes: number;
  baseline?: Estimate | null;
  controlError?: string | null;
  opportunities: Opportunity[];
  scanAt: number;
  scanStatus: string;
  /** The Manager's move: 'home' or 'excursion' (null while it holds). */
  kind?: string | null;
  activity?: { fresh: boolean; idleSeconds: number };
  execution?: DecisionExecution;
  confirmation?:
    | (Omit<OptimizerConfirmation, 'requiredSeconds'> & {
        samples: number;
        since: number;
        kind?: string;
        requiredSeconds?: number;
      })
    | null;
  limits: {
    switchesUsed: number;
    switchLimit: number;
    downtimeMinutesUsed: number;
    downtimeMinutesLimit: number;
    nextRunAt: number;
  };
  runs: {
    id: number;
    at: number;
    model: string;
    result: string;
    downtime?: number | null;
    /** 'home', 'excursion' or 'recovery'; runs saved before beta 58 also carry trial fields,
     * which are not read. */
    decision: { kind?: string; reason?: string | null };
  }[];
};
const holdNames: Record<string, string> = {
  protected: 'Holding the current model',
  memory: 'Memory',
  temperature: 'Temperature',
  power: 'Power',
  identity: 'Provider identity',
  readiness: 'Model readiness',
  network: 'Demand evidence',
  daily_limit: 'Daily limits',
  retry: 'Retry wait',
  confirmation: 'Confirming opportunity',
  minimum_run: 'Minimum observation',
  trial: 'Trial observation',
  earnings_evidence: 'Earnings evidence',
  freshness: 'Waiting for fresh readings',
  selection: 'Model selection',
  gain: 'Earnings improvement',
  observation: 'Observing',
  off: 'Automation off',
  switching: 'Switching',
};
function ExecutionHistory({
  value,
  enabled,
}: {
  value?: DecisionExecution;
  enabled: boolean;
}) {
  if (!value) return null;
  const current = value.current;
  return (
    <div className="decision-execution">
      {current && (
        <div
          className={`decision-now ${!value.fresh && enabled ? 'notice' : ''}`}
          role="status"
        >
          <strong>
            {value.fresh
              ? (holdNames[current.code] ?? current.phase)
              : 'Last recorded decision'}
            {current.target ? ` · ${shortModel(current.target)}` : ''}
          </strong>
          <p>{current.reason}</p>
          <small>
            {num(current.observedSeconds / 60, 1)} min in this state · checked{' '}
            {age(current.updated)}
          </small>
          {!value.fresh && enabled && (
            <small>Not current: the decision loop hasn’t reported lately.</small>
          )}
        </div>
      )}
      <StdRows foot>
        <FoldRow
          label="What the Manager checked"
          line="Each state it held in the last 24 hours"
        >
          {!!value.totals.length && (
            <div className="decision-totals">
              {value.totals.map((t) => (
                <span key={t.code}>
                  {holdNames[t.code] ?? t.code}
                  <strong>{num(t.seconds / 60, 1)} min</strong>
                </span>
              ))}
            </div>
          )}
          <div className="decision-history">
            {value.history.slice(0, 20).map((r) => (
              <article key={r.id}>
                <div>
                  <strong>
                    {holdNames[r.code] ?? r.phase}
                    {r.target ? ` · ${shortModel(r.target)}` : ''}
                  </strong>
                  <time>
                    {new Date(r.at * 1000).toLocaleString([], {
                      month: 'short',
                      day: 'numeric',
                      hour: 'numeric',
                      minute: '2-digit',
                    })}
                  </time>
                </div>
                <p>{r.reason}</p>
                <small>
                  {num(r.observedSeconds / 60, 1)} min
                  {r.requiredSeconds > 0 && r.phase === 'confirming'
                    ? ` · ${num(r.confirmationSeconds / 60, 1)} / ${num(r.requiredSeconds / 60, 0)} min confirming`
                    : ''}
                </small>
              </article>
            ))}
          </div>
          {!value.history.length && <p className="muted">—</p>}
        </FoldRow>
      </StdRows>
    </div>
  );
}
// The Manager's moves (demand_optimizer.py begin_manager, begin_recovery). Runs saved before
// beta 58 (trials, upgrades) read as an earlier switch.
const runKinds: Record<string, string> = {
  home: 'Back to the Manager’s model',
  recommend: 'Move to Recommended',
  excursion: 'Excursion',
  recovery: 'Stall recovery restart',
};
const scope = (estimate?: Pick<Estimate, 'scope'> | null) =>
  ({
    current_session_30m: 'Last 30 min',
    weekday_time: 'Same weekday & time',
    daytype_time: 'Same day type & time',
    all_observed_hours: 'All hours · 30 days',
    similar_demand: 'Similar demand',
  })[estimate?.scope ?? ''] ?? 'No paid history yet';
const signalName: Record<string, string> = {
  spike: 'Sustained spike',
  watching: 'Checking spike',
  normal: 'Normal demand',
  stale: 'Stale demand',
  no_headroom: 'No Mac serving it',
  learning: 'Learning demand',
};
const timingScope = (row: Opportunity) =>
  row.costScope === 'mac_history'
    ? `from ${row.timingSamples ?? 'recent'} switches on this Mac; this model not timed yet`
    : row.costScope === 'unmeasured'
      ? 'a first guess; not timed yet'
      : `from ${row.timingSamples ?? 'recent'} switch${row.timingSamples === 1 ? '' : 'es'} to it, with warm-up`;

/** The Manager's limits, inside the plan's Fine-tune fold. */
export function DemandSettings({
  value,
  onChange,
  disabled,
}: {
  value: DemandRules;
  onChange: (next: DemandRules) => void;
  disabled: boolean;
}) {
  const number = (key: TunedKey, label: string, unit: string, hint: string) => (
    <NumberSetting
      key={key}
      id={`tune-${key}`}
      label={label}
      unit={unit}
      hint={hint}
      disabled={disabled}
      value={value[key]}
      range={tuningRanges[key]}
      onChange={(next) => onChange({ ...value, [key]: snap(key, next) })}
    />
  );
  const confirmTooLong = value.confirmationMinutes > value.minRunMinutes;
  return (
    <div className="demand-auto-settings">
      <div className="demand-rule-grid">
        {number(
          'minRunMinutes',
          'Stay on a model at least',
          'min',
          'Before an excursion after a switch.',
        )}
        {number(
          'confirmationMinutes',
          'Confirm network evidence for',
          'min',
          confirmTooLong
            ? 'Must be no longer than the minimum run.'
            : 'Evidence must hold this long first.',
        )}
        {number(
          'memoryHeadroomGB',
          'Extra memory above load requirement',
          'GB',
          'Never below 1 GB.',
        )}
        {number(
          'maxSwitchesPerDay',
          'Maximum automatic moves in 24 hours',
          'moves',
          `Excursions only; never more than ${EXCURSIONS_PER_DAY} a day.`,
        )}
      </div>
    </div>
  );
}

export function DemandAutoPanel({
  data,
  stale,
}: {
  data?: DemandAutoData;
  stale: boolean;
}) {
  const navigation = useAppNavigation();
  const [comparisonModel, setComparisonModel] = useState('');
  if (!data)
    return (
      <section className="panel demand-auto-panel">
        <h2>Would switching pay more?</h2>
        <p className="muted">—</p>
      </section>
    );
  const alternatives = comparisonOrder(data.opportunities);
  const best =
    alternatives.find((r) => r.model === comparisonModel) ??
    alternatives.find((r) => r.model === data.target) ??
    alternatives[0];
  const baseline = data.baseline;
  const now = Date.now() / 1000;
  // Only excursion starts count toward the Manager's daily limit.
  const excursions = excursionsInDay(data.runs, data.limits.switchLimit, now);
  const confirmation = data.confirmation;
  const required =
    confirmation?.requiredSeconds ?? data.policy.confirmationMinutes * 60;
  const scanStale =
    stale ||
    Date.now() / 1000 - data.scanAt > 120 ||
    data.scanStatus === 'stale';
  const actual = data.execution?.current;
  const actualFresh =
    !!data.execution?.fresh &&
    !scanStale &&
    actual?.model === data.currentModel &&
    (!data.enabled || actual?.mode === 'demand');
  const controllerFresh =
    !stale &&
    now - data.at <= 45 &&
    now - data.at >= -5 &&
    data.execution?.fresh &&
    actual?.model === data.currentModel &&
    actual?.mode === 'demand';
  const showConfirmation = !!(
    data.enabled &&
    confirmation &&
    controllerFresh &&
    actual?.phase !== 'switching' &&
    (confirmation.status != null ||
      (actual?.phase === 'confirming' && actual.target === confirmation.model))
  );
  const actualTarget =
    actualFresh && actual && ['confirming', 'switching'].includes(actual.phase)
      ? actual.target
      : null;
  return (
    <section className="panel demand-auto-panel">
      <div className="panel-heading">
        <div>
          <h2>Would switching pay more?</h2>
        </div>
      </div>
      <div className="demand-auto-state">
        <span
          className={`status-pill ${data.enabled && actualFresh && actual?.phase !== 'waiting' ? 'good' : 'warn'}`}
        >
          {showConfirmation &&
          confirmation?.status &&
          (confirmation.expiresAt == null || now < confirmation.expiresAt)
            ? `On · ${confirmation.status === 'paused' ? 'confirmation paused' : confirmation.status === 'ready' ? 'earnings confirmed' : 'confirming earnings'}`
            : scanStale || (data.enabled && !actualFresh)
              ? 'Waiting for fresh status'
              : data.enabled
                ? `On · ${actual?.phase === 'waiting' ? 'waiting' : actual?.phase === 'confirming' ? 'confirming' : actual?.phase === 'switching' ? 'switching' : 'watching'}`
                : 'Manager off · preview'}
        </span>
        <span className="small muted">Demand source · {age(data.scanAt)}</span>
      </div>
      {(scanStale ||
        data.controlError ||
        !data.enabled ||
        !data.execution?.current) && (
        <p
          className={scanStale || data.controlError ? 'notice' : 'small muted'}
        >
          {scanStale ? 'Saved comparison, not live.' : data.reason}
        </p>
      )}
      {data.controlError && (
        <div className="controller-review-actions">
          <p className="footnote">
            Automatic switching is held; the serving model and your settings are
            unchanged.
          </p>
          <button
            type="button"
            className="text-link"
            onClick={() => navigation.navigate('now#controls')}
          >
            Review model controls →
          </button>
          <button
            type="button"
            className="text-link"
            onClick={() => navigation.navigate('help#feedback')}
          >
            Help & feedback →
          </button>
        </div>
      )}
      <ExecutionHistory
        value={
          data.execution ? { ...data.execution, fresh: actualFresh } : undefined
        }
        enabled={data.enabled}
      />
      {showConfirmation && confirmation && (
        <ConfirmationProgress
          value={{ ...confirmation, requiredSeconds: required }}
          now={now}
        />
      )}
      <div className="demand-comparison-heading">
        <div>
          <strong>
            {scanStale || !actualFresh
              ? 'Saved comparison'
              : !data.enabled
                ? 'Opportunity preview · Manager off'
                : actualTarget
                  ? `${actual?.phase === 'switching' ? 'Switching to' : 'Confirming'} ${shortModel(actualTarget)}`
                  : actual?.phase === 'waiting'
                    ? 'Waiting to evaluate'
                    : `Keeping ${shortModel(data.currentModel ?? 'the current model')}`}
          </strong>
          {/* The reason is the decision box's above (Andrew, Oct 8: once, not twice). */}
          {!actualFresh && (
            <p className="small muted">Not current: waiting for fresh readings.</p>
          )}
        </div>
        {!!alternatives.length && (
          <label>
            Compare with
            <Choice
              value={best?.model ?? ''}
              onChange={setComparisonModel}
              label="Compare Manager alternative"
              options={alternatives.map((row) => ({
                value: row.model,
                label: `${shortModel(row.model)}${!row.selected ? ' · outside your pool' : ''}`,
              }))}
            />
          </label>
        )}
      </div>
      <div className="demand-auto-comparison">
        <div>
          <span>
            Current · {shortModel(data.currentModel ?? 'current model')}
          </span>
          <strong>
            {perHour(baseline?.recentGuardRate ?? baseline?.rate)}
          </strong>
          <small>
            {baseline?.recentGuardRate != null
              ? 'Settled paid, last 5 min'
              : `Observed history · ${scope(baseline).toLowerCase()}`}
          </small>
          {baseline && baseline.recentGuardRate != null && (
            <small>
              {baseline.recent ? 'Session average' : 'Average'}{' '}
              {perHour(baseline.rate)} · {scope(baseline).toLowerCase()}
            </small>
          )}
          {data.activity && !scanStale && data.activity.fresh && (
            <small>
              {data.activity.idleSeconds > 0
                ? `${num(data.activity.idleSeconds / 60, 1)} min without local work`
                : 'Local work is active'}
            </small>
          )}
        </div>
        <div>
          <span>
            {best ? shortModel(best.model) : 'Alternative model'} ·{' '}
            {best?.model === actualTarget
              ? 'controller candidate'
              : 'comparison only'}
          </span>
          <strong>{perHour(best?.estimate?.rate)}</strong>
          <small>
            {best?.estimate?.forecastUsable
              ? 'Matched paid history'
              : 'Thin paid history'}
          </small>
          {best?.estimate && (
            <p>
              {num(best.estimate.hours, 1)} h · {plural(best.estimate.days, 'date')}
              {typeof best.estimate.asOf === 'number' &&
              Number.isFinite(best.estimate.asOf)
                ? ` · latest ${age(best.estimate.asOf).toLowerCase()}`
                : ''}
            </p>
          )}
          <small>
            {best
              ? (signalName[best.signal.status ?? ''] ?? 'Waiting for load')
              : '—'}{' '}
            · Load {num(best?.signal.pressure, 2)}
          </small>
          {best?.reason && (
            <p className="demand-candidate-blocker">{best.reason}</p>
          )}
          {best?.eligible && !scanStale && (
            <small>
              {best.model === data.target
                ? 'Next in line.'
                : 'Eligible; another may go first.'}
            </small>
          )}
        </div>
      </div>
      {best?.netGainUsd != null ? (
        <div className="demand-switch-comparison">
          <div className="demand-auto-economics">
            <div>
              <span>
                Switching advantage · next {data.planningMinutes / 60}h
                <InfoTip label="How this comparison works" className="align-start">
                  Compares {shortModel(best.model)}’s cautious rate with the
                  current model’s protected rate over the next{' '}
                  {data.planningMinutes / 60}h, minus pay lost while loading
                  (about {num(best.outboundSeconds, 0)} s, {timingScope(best)}).
                  Below zero means staying should earn more; it is not a loss
                  from your balance.{' '}
                  {best.paybackMinutes != null
                    ? `Loading is repaid after about ${num(best.paybackMinutes, 1)} min if these rates hold.`
                    : 'These rates don’t repay the loading time.'}
                </InfoTip>
              </span>
              <strong className={best.netGainUsd > 0 ? 'good-text' : ''}>
                {money(best.netGainUsd)}
              </strong>
            </div>
            <div>
              <span>Stay · protected rate</span>
              <strong>{perHour(baseline?.upper)}</strong>
            </div>
            <div>
              <span>Switch · cautious rate</span>
              <strong>{perHour(best.estimate?.lower)}</strong>
            </div>
          </div>
        </div>
      ) : (
        best && (
          <p className="notice">
            Not enough comparable paid history to estimate a switch.
          </p>
        )
      )}

      <div className="demand-auto-limits small muted">
        <span>
          {excursions.used} / {excursions.limit} excursions in 24h
        </span>
        <span>
          {num(data.limits.downtimeMinutesUsed, 1)} /{' '}
          {data.limits.downtimeMinutesLimit} min downtime
          <InfoTip label="What limits a switch?" className="align-end">
            Each move needs free memory (plus {data.policy.memoryHeadroomGB} GB
            margin), AC power, a safe temperature and fresh readings; Darkbloom
            0.9.9+ finishes accepted requests first. A model that fails to load
            as an automatic move is skipped for 24 h, then 48 and 96 h; a failed
            switch restores the previous model. Keep BloomGauge open and
            the Mac awake.
          </InfoTip>
        </span>
      </div>
      {!data.enabled && (
        <p className="footnote">Preview only · applies when the Manager is on.</p>
      )}
      <StdRows foot>
        <FoldRow
          className="demand-opportunities"
          label="Why each model is held"
          line={`${data.opportunities.length} checks`}
        >
          <div className="demand-opportunity-grid">
            {data.opportunities.map((row) => (
              <article key={row.model}>
                <div>
                  <strong>{shortModel(row.model)}</strong>
                  <span>
                    {row.current
                      ? 'Current'
                      : row.eligible && !scanStale
                        ? 'Clears checks'
                        : 'Holding'}
                  </span>
                </div>
                <p>
                  {signalName[row.signal.status ?? ''] ?? 'Waiting for load'}
                  {row.signal.pressureRatio != null
                    ? ` · Load ${timesUsual(row.signal.pressureRatio)}`
                    : ''}
                </p>
                <DarkbloomDay value={row.darkbloom} />
                <dl>
                  <div>
                    <dt>Load</dt>
                    <dd>{num(row.signal.pressure, 2)}</dd>
                  </div>
                  <div>
                    <dt>Observed</dt>
                    <dd>{perHour(row.estimate?.rate)}</dd>
                  </div>
                  <div>
                    <dt>Estimate</dt>
                    <dd>
                      {row.estimate?.forecastUsable ? 'Matched' : 'Uncertain'}
                    </dd>
                  </div>
                  <div>
                    <dt>Available after unload</dt>
                    <dd>{num(row.loadBudget?.afterUnloadGB, 1)} GB</dd>
                  </div>
                  {!!row.loadBudget?.reclaimableGB && (
                    <div>
                      <dt>Cache cleared first</dt>
                      <dd>up to {num(row.loadBudget.reclaimableGB, 1)} GB</dd>
                    </div>
                  )}
                  <div>
                    <dt>Needed, with margin</dt>
                    <dd>
                      {row.loadBudget
                        ? num(row.loadBudget.requiredGB + row.extraMemoryGB, 1)
                        : '—'}{' '}
                      GB
                    </dd>
                  </div>
                </dl>
                {row.reason && <p>{row.reason}</p>}
                {row.failureCooldownUntil != null && (
                  <p>
                    Load-failure retry after{' '}
                    {new Date(
                      row.failureCooldownUntil * 1000,
                    ).toLocaleTimeString([], {
                      hour: 'numeric',
                      minute: '2-digit',
                    })}
                  </p>
                )}
                {row.estimate && (
                  <small>
                    {num(row.estimate.hours, 1)} h · {scope(row.estimate)}
                  </small>
                )}
                {row.conditional && (
                  <p className="small">
                    {num(row.conditional.hours, 1)} h at similar Load ·{' '}
                    {plural(row.conditional.days, 'date')}
                    {row.conditional.usable ? '' : ' · still learning'}
                  </p>
                )}
              </article>
            ))}
          </div>
        </FoldRow>
        {data.runs.length > 0 && (
          <FoldRow
            className="demand-attempts"
            label="Recent automatic attempts"
            line={plural(data.runs.length, 'attempt')}
          >
            {data.runs.map((run) => (
              <article key={run.id}>
                <strong>
                  {shortModel(run.model)} · {run.result}
                </strong>
                <p>
                  {new Date(run.at * 1000).toLocaleString()} ·{' '}
                  {run.downtime != null
                    ? `${num(run.downtime, 0)}s downtime`
                    : 'downtime —'}
                </p>
                <small>
                  {runKinds[run.decision.kind ?? ''] ?? 'Earlier switch'}
                </small>
                {run.decision.reason && <p>{run.decision.reason}</p>}
              </article>
            ))}
          </FoldRow>
        )}
      </StdRows>
    </section>
  );
}

/** The model's last day across Darkbloom, under its own Load line: Darkbloom's label, the
 * requests turned away and how busy its machines were. Nothing without a fresh reading. */
export function DarkbloomDay({ value }: { value: unknown }) {
  const facts = readModelFacts(value);
  const line = facts
    ? factsLine(facts, { lead: 'Darkbloom, last 24 h', tokens: false })
    : '';
  return line ? <p className="small">{line}</p> : null;
}

/** A typed value with its range. Commits on blur or Enter so partial typing isn't snapped. */
export function NumberSetting({
  id,
  label,
  unit,
  hint,
  value,
  range,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  unit: string;
  hint: string;
  value: number;
  range: { min: number; max: number; step: number };
  disabled: boolean;
  onChange: (next: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft === null) return;
    const next = Number(draft);
    setDraft(null);
    if (draft.trim() !== '' && Number.isFinite(next) && next !== value)
      onChange(next);
  };
  const show = (v: number) => String(Number(v.toFixed(3)));
  return (
    <div className="tune-setting">
      <label htmlFor={id}>{label}</label>
      <div className="tune-input">
        <input
          id={id}
          type="number"
          inputMode="decimal"
          min={range.min}
          max={range.max}
          step={range.step}
          disabled={disabled}
          value={draft ?? show(value)}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commit();
            if (event.key === 'Escape') setDraft(null);
          }}
        />
        <span>{unit}</span>
      </div>
      <small>
        {hint} {show(range.min)}–{show(range.max)} {unit}.
      </small>
    </div>
  );
}
