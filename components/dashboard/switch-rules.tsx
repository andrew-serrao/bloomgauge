'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import { countFeature } from '@/lib/feature-counts';
import { classLabel } from '@/lib/macs-like-yours';
import { modelColor } from '@/lib/model-earnings';
import { endExcursionRequest } from '@/lib/optimizer-control';
import {
  pressureText,
  readZonesView,
  viewYardstick,
  yardstickLevels,
  yardstickText,
  zoneTable,
} from '@/lib/pay-zones';
import { timesUsual } from '@/lib/glossary';
import { readStatusJSON } from '@/lib/connection-status';
import { paceCents } from '@/lib/earnings-pulse';
import { readManager } from '@/lib/optimizer-manager';
import { ModelStandingTable } from './model-standing';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  markValues,
  costFor,
  crossing,
  curveFor,
  curveZones,
  DEFAULT_COST,
  defaultRule,
  draftChanged,
  draftOf,
  editRule,
  GO_BACK_PAUSE_MINUTES,
  homeUsual,
  labels,
  level,
  loadedNote,
  liveRulesView,
  lockText,
  MANAGER_CONTROL_PATH,
  managerMode,
  MAX_RULES,
  payAt,
  payAtClamped,
  perHour,
  readSwitchRules,
  readSwitchRulesWeek,
  replay,
  replayContext,
  ownScales,
  ruleBlocker,
  rulesAnswer,
  rulesToSave,
  saveRequest,
  signed,
  simulateRule,
  spikeLane,
  summary,
  SWITCH_RULES_ACTION,
  SWITCH_RULES_PATH,
  SWITCH_RULES_WEEK_PATH,
  tripEnding,
  usd,
  warningsFor,
  type Draft,
  type Mode,
  type PayCurve,
  type ReplayContext,
  type ReplayRule,
  type Rule,
  type RuleSim,
  type SwitchRulesView,
  type WeekSeries,
} from '@/lib/switch-rules';
import { compactName } from '@/lib/manager-defaults';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { useNetworkView } from './macs-like-yours';
import { ZoneBar, ZoneKey, ZoneTicks } from './pay-zone-bar';
import { SwitchRuleRow, type WeekState } from './switch-rules-row';
import { SwitchRulesCurves } from './switch-rules-curves';
import { SwitchRulesWeek, type Plan } from './switch-rules-week';
import { OtherFigureTag } from './source-tag';

type Tab = 'rules' | 'curves' | 'week';
const TABS: [Tab, string][] = [
  ['rules', 'Rules'],
  ['curves', 'Pay by load'],
  ['week', 'Last week'],
];
const TAB_KEY = 'bloom.switch-rules.view';
const NOW_LINK = 'Control › Now';
const remembered = (): Tab => {
  try {
    const v = localStorage.getItem(TAB_KEY);
    return v === 'curves' || v === 'week' ? v : 'rules';
  } catch {
    return 'rules';
  }
};
const remember = (tab: Tab) => {
  try {
    localStorage.setItem(TAB_KEY, tab);
  } catch {
    /* A remembered view is a convenience. */
  }
};
const clock = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });
const errorOf = (value: unknown) =>
  value &&
  typeof value === 'object' &&
  'error' in value &&
  typeof value.error === 'string'
    ? value.error
    : null;

/** Control → Manager Switching Rules (beta 52; beta 58: Off · Custom rules, Off the default;
 * Standard went with the home model in 1.66): per model, when to leave the model the Manager
 * runs for it and when to come back. Everything is a draft until Save rules; warnings never stop a
 * save. Pay figures are network estimates for Macs with each model loaded (lib/switch-rules.ts);
 * the engine decides on demand only. On the Mac and the owner's phone. */
/** Under Autopilot, the line over the rules (the Manager steps back while enrolled). */
export const AUTOPILOT_RULES_LINE =
  'Autopilot is on, so the Manager isn’t switching. These rules apply once you go back to Manager.';

export function SwitchRules({
  paused,
  autopilot = false,
}: {
  paused: boolean;
  /** Enrolled in Darkbloom Autopilot: the rules stay viewable and editable, and say they wait. */
  autopilot?: boolean;
}) {
  const active = useScreenActive();
  const visible = usePageVisible();
  const { mobile, navigate } = useAppNavigation();
  const [view, setView] = useState<SwitchRulesView | null>(null);
  const [status, setStatus] = useState<'loading' | 'ok' | 'missing' | 'error'>(
    'loading',
  );
  const [loadError, setLoadError] = useState('');
  const [reload, setReload] = useState(0);
  const [week, setWeek] = useState<WeekSeries | null>(null);
  const [weekState, setWeekState] = useState<WeekState>('loading');
  const { data: net, error: netError } = useNetworkView(true, paused);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [tab, setTab] = useState<Tab>(remembered);
  const [selected, setSelected] = useState<string | null>(null);
  const [plan, setPlan] = useState<Plan>('setup');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState('');
  const [saveError, setSaveError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [goBack, setGoBack] = useState<'ask' | 'sending' | null>(null);
  const [goBackText, setGoBackText] = useState('');
  const [zonesView, setZonesView] = useState<ReturnType<
    typeof readZonesView
  > | null>(null);

  // The rules, every 30 s while on screen (each GET runs the Manager's whole decision). No such endpoint (an older BloomGauge on the Mac):
  // 'missing', and the page says so.
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 30000,
      repeat: !paused,
      load: async (signal) => {
        const response = await fetch(SWITCH_RULES_PATH, {
          cache: 'no-store',
          signal,
        });
        if ([404, 405, 501].includes(response.status)) return null;
        if (!response.ok)
          throw new Error('Manager Switching Rules could not be refreshed. Retrying.');
        return readSwitchRules(await response.json().catch(() => undefined));
      },
      onValue: (value) => {
        if (!value) {
          setStatus('missing');
          return;
        }
        setView(value);
        setStatus('ok');
        setLoadError('');
      },
      onError: (e) => {
        setLoadError(e.message);
        setStatus((s) => (s === 'loading' ? 'error' : s));
      },
    });
  }, [active, visible, paused, reload]);

  // The Manager's live mode and its evidence switch (the control status), every 30 s while on
  // screen (pass 3): whether rules wait for the Manager follows it, not a stale rules poll.
  const [manager, setManager] = useState<ReturnType<typeof managerMode>>(null);
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 30000,
      repeat: !paused,
      load: async (signal) =>
        managerMode(await sharedGet(MANAGER_CONTROL_PATH, 2500, signal)),
      onValue: setManager,
      onError: () => {},
    });
  }, [active, visible, paused]);

  // Last week's demand, every 10 minutes (the engine caches it as long).
  const missing = status === 'missing';
  useEffect(() => {
    if (!active || !visible || missing) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 10 * 60_000,
      timeoutMs: 30000,
      repeat: !paused,
      load: async (signal) => {
        const response = await fetch(SWITCH_RULES_WEEK_PATH, {
          cache: 'no-store',
          signal,
        });
        if ([404, 405, 501].includes(response.status)) return null;
        if (!response.ok) throw new Error('Last week is unavailable.');
        return readSwitchRulesWeek(
          await response.json().catch(() => undefined),
        );
      },
      onValue: (value) => {
        setWeek(value);
        setWeekState(value ? 'ok' : 'missing');
      },
      onError: () => setWeekState((s) => (s === 'loading' ? 'missing' : s)),
    });
  }, [active, visible, paused, missing]);

  // The pay zones' yardstick, read as Model demand reads it (lib/pay-zones.ts viewYardstick: the
  // same zones view, one code path, one fallback), so Fair / Good / Great mean the same $/h here:
  // this Mac's own warm hours, all models, last 7 days; Gemma's usual until 24 of them. Every 5
  // minutes (the Mac refreshes those hours every 10); a failed read keeps the last good one.
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 5 * 60_000,
      timeoutMs: 30000,
      retryMs: 10000,
      repeat: !paused,
      load: async (signal) => {
        const now = Math.floor(Date.now() / 1000);
        return readZonesView(
          await sharedGet(
            `/api/optimizer?view=zones&from=${now - 3600}&to=${now}`,
            50000,
            signal,
            (r) => readStatusJSON(r, 'Manager status'),
            25000,
          ),
        );
      },
      onValue: setZonesView,
      onError: () => {},
    });
  }, [active, visible, paused]);
  const { yardstick } = useMemo(
    () =>
      viewYardstick(
        zonesView,
        readManager(zonesView?.manager),
        zoneTable(zonesView?.classZones ?? null),
      ),
    [zonesView],
  );
  const levels = useMemo(() => yardstickLevels(yardstick), [yardstick]);
  // Every model in a few words (model_standing.py): both lanes' verdicts and this Mac's own pay.
  const standing = useMemo(
    () => readManager(zonesView?.manager)?.standing ?? null,
    [zonesView],
  );
  // The key's line under the swatches, Model demand's own words.
  const zoneVs = levels ? yardstickText(yardstick, paceCents) : undefined;

  const cur = draft ?? (view ? draftOf(view) : null);
  // Off (the default: Andrew's Autopilot pivot, Oct 8) or Custom rules (this editor). Standard
  // (mode 'manager') went with the home model in 1.66; an older save reads as Off.
  const mode: Mode = cur?.mode ?? 'off';
  const managerHome = view?.managerHome ?? view?.trip?.home ?? null;
  const home = managerHome;
  const models = useMemo(() => view?.models ?? [], [view]);
  const ruleModels = useMemo(
    () => models.filter((m) => m.id !== home),
    [models, home],
  );
  const ids = ruleModels.map((m) => m.id);
  const idsKey = ids.join('|');
  const lbl = useMemo(
    () =>
      labels([
        ...models,
        ...(home && !models.some((m) => m.id === home)
          ? [{ id: home, name: null }]
          : []),
      ]),
    [models, home],
  );
  const homeName = home ? lbl.short(home) : 'home';
  const homeModel = models.find((m) => m.id === home) ?? null;
  // The Manager's demand-spike lane is off in release builds: then no Manager trips are
  // replayed, no Manager's point or 2× note is shown, and its points can't be used.
  const spike = spikeLane(view);

  // Pay curves: loaded-only network estimates for this Mac's class (once the network view has
  // answered, or failed: then all Macs' figures, labelled as such).
  const netReady = !!net || !!netError;
  const curves = useMemo(() => {
    const out: Record<string, PayCurve | null> = {};
    if (!netReady) return out;
    for (const id of [...(home ? [home] : []), ...idsKey.split('|')])
      if (id) out[id] = curveFor(id, net ?? null);
    return out;
  }, [net, netReady, home, idsKey]);
  const hu = useMemo(
    () =>
      homeUsual(
        home ? (curves[home] ?? null) : null,
        home ? week?.models[home] : null,
        homeModel?.usual ?? null,
        net ?? null,
        home,
      ),
    [curves, week, home, homeModel?.usual, net],
  );
  const T = hu?.usd ?? null;

  // The replay: rebuilt when the week, curves or this Mac's switch costs change, not on every
  // 15-second read of the rules.
  const costKey = view
    ? JSON.stringify([
        view.costInputs,
        view.policy,
        view.budget.voluntaryPerDay,
        models.map((m) => [
          m.id,
          m.cost,
          m.available,
          m.downloaded,
          m.inHomePair,
        ]),
      ])
    : '';
  // Each model's curve matched to this Mac's own paid hours this week (none: as it is).
  const scales = useMemo(
    () => (week ? ownScales(week, curves) : {}),
    [week, curves],
  );
  const ctx = useMemo<ReplayContext | null>(() => {
    if (!view || !week || !home || !curves[home]) return null;
    const byId = new Map(models.map((m) => [m.id, m]));
    return replayContext({
      home,
      week,
      curves,
      policy: view.policy,
      budget: view.budget,
      managerModels: spike
        ? ruleModels
            .filter((m) => m.available && m.downloaded && !m.inHomePair)
            .map((m) => m.id)
        : [],
      scales,
      cost: (model, p, homePay, homeP) => {
        const c = curves[model];
        return costFor(byId.get(model)?.cost ?? DEFAULT_COST, view.costInputs, {
          pay: c ? payAtClamped(c, p) * (scales[model]?.scale ?? 1) : 0,
          homePay,
          pressure: p,
          homePressure: homeP,
        }).total;
      },
    });
    // costKey stands for the view's cost inputs, policy and models.
  }, [week, home, curves, scales, costKey, spike]);
  const stay = useMemo(() => (ctx ? replay(ctx, []) : null), [ctx]);
  const homeBand = useMemo<[number, number] | null>(() => {
    if (!ctx || !home) return null;
    const xs = [...ctx.pay[home]].filter(Number.isFinite).sort((a, b) => a - b);
    return xs.length >= 144
      ? [xs[Math.floor(xs.length * 0.25)], xs[Math.floor(xs.length * 0.75)]]
      : null;
  }, [ctx, home]);

  const crossings = useMemo(
    () =>
      Object.fromEntries(
        ids.map((id) => [id, crossing(curves[id] ?? null, T)]),
      ),
    [curves, T, idsKey],
  );
  const ruleOf = (id: string): Rule =>
    cur?.rules[id] ??
    defaultRule(models.find((m) => m.id === id) ?? null, crossings[id] ?? null);
  const blockers = Object.fromEntries(
    ruleModels.map((m) => [m.id, ruleBlocker(m, home)]),
  );
  const replayRules: ReplayRule[] = ruleModels
    .filter((m) => !blockers[m.id] && ruleOf(m.id).allowed)
    .map((m) => ({ model: m.id, ...ruleOf(m.id) }));
  const rulesKey = JSON.stringify(replayRules);
  // With the demand-spike lane off, "Manager alone" is always staying home: no row, no plan.
  const managerLabel = spike ? 'Manager alone (approximation)' : null;
  const sum = useMemo(
    () => (ctx ? summary(ctx, replayRules, mode, homeName, spike) : null),
    [ctx, rulesKey, mode, homeName, spike],
  );
  // One replay per rule as it is set, kept for this week and these curves.
  const sims = useRef<{ ctx: ReplayContext | null; map: Map<string, RuleSim> }>(
    { ctx: null, map: new Map() },
  );
  const simFor = (id: string, rule: Rule): RuleSim | null => {
    if (!ctx || !stay) return null;
    if (sims.current.ctx !== ctx) sims.current = { ctx, map: new Map() };
    const key = `${id}|${rule.switchAt}|${rule.backBelow}|${rule.holdMinutes}`;
    let s = sims.current.map.get(key);
    if (!s) {
      s = simulateRule(ctx, { model: id, ...rule }, stay);
      sims.current.map.set(key, s);
    }
    return s;
  };

  // Edits make a draft from what's saved; nothing is sent until Save rules.
  const latest = useRef({ view, cur, ruleOf });
  latest.current = { view, cur, ruleOf };
  const onRule = useCallback((id: string, patch: Partial<Rule>) => {
    const { view: v, cur: c, ruleOf: rule } = latest.current;
    if (!v || !c) return;
    setDraft({ ...c, rules: { ...c.rules, [id]: editRule(rule(id), patch) } });
    setSaved('');
    setSaveError('');
  }, []);
  const setMode = (next: Mode) => {
    if (!cur) return;
    setDraft({ ...cur, mode: next });
    setSaved('');
  };

  async function save() {
    if (!view || !cur || saving) return;
    setSaving(true);
    setSaveError('');
    setSaved('');
    const body = saveRequest(view, cur);
    try {
      const response = await fetch(SWITCH_RULES_PATH, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': SWITCH_RULES_ACTION,
        },
        body: JSON.stringify(body),
      });
      const value: unknown = await response.json().catch(() => null);
      if (response.status === 409) {
        // Saved elsewhere meanwhile (the phone, the Mac, or BloomGauge's own repair): keep the
        // edits, read the new revision, and let the person save again.
        setConflict(true);
        setReload((n) => n + 1);
        return;
      }
      if (!response.ok)
        throw new Error(
          errorOf(value) ?? 'Could not save your rules. Nothing changed.',
        );
      countFeature('action.switch_rules_saved');
      if (body.mode !== view.mode) countFeature('action.switch_rules_mode');
      const next = readSwitchRules(value);
      if (next) setView(next);
      else setReload((n) => n + 1);
      setDraft(null);
      setConflict(false);
      setSaved('Saved. BloomGauge uses these rules from its next check.');
    } catch (e) {
      setSaveError(
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : 'The reply was interrupted. Checking what was saved…',
      );
      setReload((n) => n + 1);
    } finally {
      setSaving(false);
    }
  }

  async function goBackNow(trial = false) {
    setGoBack('sending');
    setGoBackText('');
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify(endExcursionRequest(crypto.randomUUID())),
      });
      const value: unknown = await response.json().catch(() => null);
      if (!response.ok)
        throw new Error(
          errorOf(value) ?? `Could not go back to ${homeName}. Try again.`,
        );
      setGoBackText(
        trial
          ? 'Ending the trial. The Manager goes back to Recommended.'
          : `Going back to ${homeName}. This rule waits ${GO_BACK_PAUSE_MINUTES} min before it can switch again.`,
      );
      setReload((n) => n + 1);
    } catch (e) {
      setGoBackText(
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : 'The reply was interrupted. Checking the switch…',
      );
    } finally {
      setGoBack(null);
    }
  }

  if (status !== 'ok' || !view || !cur)
    return (
      <section
        className="panel switch-rules"
        aria-labelledby="switch-rules-title"
      >
        <h2 id="switch-rules-title" className="std-card-title">
          Rules
        </h2>
        {status === 'missing' ? (
          <p className="notice" role="status">
            Manager Switching Rules needs a newer BloomGauge on your Mac. Once it’s updated,
            you can set your own points here for when to leave the model the Manager runs
            for another one and when to come back.
          </p>
        ) : (
          <div className="empty">
            {status === 'error' ? loadError : 'Loading switch rules…'}
          </div>
        )}
      </section>
    );

  const changed = draftChanged(view, cur);
  const locked = saving || !view.canManage;
  // Whether rules wait for the Manager follows its live mode (pass 3), not a stale poll.
  const live = liveRulesView(view, manager?.on ?? null);
  const lock = live.available ? '' : lockText(live.reason, homeName);
  // The page's first line: what the saved rules do now (or why they wait).
  const answer = rulesAnswer(
    live,
    home ? lbl.short(home) : null,
    home,
    manager?.on ? manager.evidence : null,
  );
  // "Control › Now" in a line is a link to it (pass 3).
  const linked = (text: string) => {
    const at = text.indexOf(NOW_LINK);
    return at < 0 ? (
      text
    ) : (
      <>
        {text.slice(0, at)}
        <button
          type="button"
          className="switch-rules-link"
          onClick={() => navigate('now')}
        >
          {NOW_LINK}
        </button>
        {text.slice(at + NOW_LINK.length)}
      </>
    );
  };
  const sel =
    selected && ids.includes(selected)
      ? selected
      : (ruleModels.find((m) => ruleOf(m.id).allowed)?.id ?? ids[0] ?? null);
  const unadjusted = Object.values(curves).some((c) => c && !c.share.adjusted);
  // The week's $ figures use the same discounted curves: say how (the Demand tab's aren't).
  const shareNote = loadedNote(
    [home, ...ids].map((id) => (id ? curves[id]?.share : null)),
  );
  const cut = rulesToSave(cur).cut;
  const homeNowPay =
    home && homeModel?.pressureNow != null
      ? payAt(curves[home] ?? null, homeModel.pressureNow)
      : null;
  const homeChoices = [
    ...new Set(
      [
        managerHome,
        cur.home ?? view.home,
        ...models
          .filter((m) => m.downloaded && m.available && !m.inHomePair)
          .map((m) => m.id),
      ].filter((x): x is string => !!x),
    ),
  ];
  const trip = view.trip;
  const rowFor = (id: string) => {
    const m = ruleModels.find((x) => x.id === id)!;
    const rule = ruleOf(id);
    return (
      <SwitchRuleRow
        key={id}
        model={m}
        rule={rule}
        name={lbl.short(id)}
        home={homeName}
        curve={curves[id] ?? null}
        homeUsd={T}
        levels={levels}
        costInputs={view.costInputs}
        homePressure={homeModel?.pressureNow ?? null}
        sim={simFor(id, rule)}
        week={weekState === 'ok' && !ctx ? 'missing' : weekState}
        mode={mode}
        tripsPerDay={ctx?.tripsPerDay ?? view.budget.voluntaryPerDay}
        spike={spike}
        blocker={blockers[id]}
        locked={locked}
        holdUntil={view.holds[id] ?? null}
        onChange={onRule}
      />
    );
  };
  const selRule = sel ? ruleOf(sel) : null;
  const selModel = sel ? ruleModels.find((m) => m.id === sel) : null;
  const chips = (
    <div className="rules-chips" role="group" aria-label="Model">
      {ruleModels.map((m) => (
        <button
          key={m.id}
          type="button"
          aria-pressed={m.id === sel}
          onClick={() => setSelected(m.id)}
        >
          <i style={{ background: modelColor(m.id) }} aria-hidden="true" />
          {lbl.short(m.id)}
          {ruleOf(m.id).allowed && !blockers[m.id] ? ' ✓' : ''}
        </button>
      ))}
    </div>
  );

  return (
    <section
      className="panel switch-rules"
      aria-labelledby="switch-rules-title"
    >
      {/* A plain card title (1.62 polish, Andrew Oct 19); the sub-tab names the page. Then the
          answer first (DESIGN.md §4), then the Off / Custom rules picker. */}
      <h2 id="switch-rules-title" className="std-card-title">
        Rules
      </h2>
      <p className="switch-rules-answer" role="status">
        {linked(answer)}
      </p>
      <div className="switch-rules-head">
        <span className="switch-rules-mac">
          {[
            net?.cell ? classLabel(net.cell) : '',
            home ? `${net?.cell ? 'r' : 'R'}uns ${lbl.full(home)}` : '',
          ]
            .filter(Boolean)
            .join(' · ')}
          {T != null ? ` (${perHour(T)} usual)` : ''}
        </span>
        <div
          className="switch-rules-who app-result-toggle"
          role="group"
          aria-label="Rules"
        >
          {(
            [
              ['off', 'Off'],
              ['custom', 'Custom rules'],
            ] as const
          ).map(([id, text]) => (
            <button
              key={id}
              type="button"
              aria-pressed={mode === id}
              disabled={locked}
              onClick={() => setMode(id)}
            >
              {text}
            </button>
          ))}
        </div>
      </div>
      {/* Andrew, Oct 29: the rules stay reachable under Autopilot, with the way back. */}
      {autopilot && (
        <p className="notice switch-rules-autopilot" role="note">
          {AUTOPILOT_RULES_LINE}{' '}
          <button
            type="button"
            className="text-link"
            onClick={() => navigate('now')}
          >
            Manual or Manager on Now ›
          </button>
        </p>
      )}
      {/* Where to change it is in the words (Control › Now is the tab beside this one).
          Neutral: rules that wait are a normal state, not a warning (DESIGN.md §4). */}
      {lock && lock !== answer && live.reason !== 'trial' && (
        <p className="switch-rules-note" role="status">
          {linked(lock)}
        </p>
      )}
      {/* Your trial (even one "until I stop") holds the Manager and the rules: end it here too,
          not only on Control › Now (Oct 29: the card said only that a trial was running). */}
      {live.reason === 'trial' && !trip && (
        <div className="notice manager-trial switch-rules-trip" role="status">
          <span>
            {goBack === 'ask'
              ? 'Back to Recommended now? Darkbloom restarts once.'
              : lock !== answer
                ? lock
                : 'End it to go back to Recommended.'}
          </span>
          {goBack === 'ask' ? (
            <span className="provider-actions">
              <Button
                variant="outline"
                disabled={!view.canManage}
                onClick={() => void goBackNow(true)}
              >
                End trial
              </Button>
              <Button variant="ghost" onClick={() => setGoBack(null)}>
                Cancel
              </Button>
            </span>
          ) : (
            <Button
              variant="outline"
              disabled={goBack === 'sending' || !view.canManage}
              onClick={() => setGoBack('ask')}
            >
              {goBack === 'sending' && <LoaderCircle className="spin" />}
              End trial
            </Button>
          )}
        </div>
      )}
      {view.remote && !view.canManage && (
        <p className="notice" role="status">
          These rules can only be viewed here. Change them in BloomGauge on your
          Mac.
        </p>
      )}
      {trip && (
        <div className="notice manager-trial switch-rules-trip" role="status">
          <span>
            <strong>
              {`Your rule: ${lbl.short(trip.model)}`}
              {trip.switchAt != null ? ` at ${level(trip.switchAt)}` : ''}
              {trip.backBelow != null
                ? `, back below ${level(trip.backBelow)}`
                : ''}
            </strong>{' '}
            {trip.startedAt != null
              ? `Switched at ${clock(trip.startedAt)}. `
              : ''}
            {tripEnding(trip)
              ? `On its way back to ${homeName}${trip.endReason ? `: ${trip.endReason.replace(/\.$/, '')}` : ''}.`
              : `Back to ${homeName} when Load stays below the return point for 10 min.`}
          </span>
          {tripEnding(trip) ? null : goBack === 'ask' ? (
            <span className="provider-actions">
              <Button
                variant="outline"
                disabled={!view.canManage}
                onClick={() => void goBackNow()}
              >
                End trip
              </Button>
              <Button variant="ghost" onClick={() => setGoBack(null)}>
                Cancel
              </Button>
            </span>
          ) : (
            <Button
              variant="outline"
              disabled={goBack === 'sending' || !view.canManage}
              onClick={() => setGoBack('ask')}
            >
              {goBack === 'sending' && <LoaderCircle className="spin" />}
              End trip
            </Button>
          )}
          {goBack === 'ask' && !tripEnding(trip) && (
            <small>
              Back to {homeName} now? This rule then waits{' '}
              {GO_BACK_PAUSE_MINUTES} min before it can switch again.
            </small>
          )}
        </div>
      )}
      {goBackText && (
        <p className="footnote switch-rules-line" role="status">
          {goBackText}
        </p>
      )}

      <p className="footnote switch-rules-intro">
        The Manager switches on pay of Macs like yours. Load rules add switching
        on demand.
      </p>
      {standing && (
        <ModelStandingTable
          standing={standing}
          name={(id) => compactName(lbl.short(id))}
        />
      )}

      {mode === 'off' ? (
        <>
          {/* With Off saved, the answer above already says so: this line is for an unsaved
              Off, or to say the custom rules are kept. */}
          {(changed || Object.keys(view.rules).length > 0) && (
            <p className="footnote">
              {changed && 'Load rules are off. The Manager still switches on pay. '}
              {Object.keys(view.rules).length > 0 &&
                'Your custom rules are kept.'}
            </p>
          )}
          {(changed || saved || saveError) && (
            <div className="switch-rules-actions">
              {changed && (
                <Button disabled={locked} onClick={() => void save()}>
                  {saving && <LoaderCircle className="spin" />}
                  Turn off
                </Button>
              )}
              <span className="switch-rules-saved" role="status">
                {saveError || saved || 'Not saved yet.'}
              </span>
            </div>
          )}
        </>
      ) : (
      <>
      <section
        className="switch-rules-summary"
        aria-label="Last week with this setup"
      >
        {sum ? (
          <>
            <span className="muted">
              Last 7 days with this setup (simulated)
            </span>
            <span>
              <strong data-tone={sum.setupNet >= 0 ? 'up' : 'down'}>
                {signed(sum.setupNet)}
              </strong>{' '}
              <span className="muted">vs staying on {homeName}</span>
            </span>
            {managerLabel && (
              <span>
                {managerLabel}: <strong>{signed(sum.managerNet)}</strong>
              </span>
            )}
            <span>
              {sum.setup.trips} switch{sum.setup.trips === 1 ? '' : 'es'} (
              {usd(sum.setup.cost)} in switching costs, already taken off) ·{' '}
              {((sum.setup.awayWindows * ctx!.step) / 3600).toFixed(1)} h away
              from {homeName}
            </span>
            {shareNote && (
              <span className="muted switch-rules-share">{shareNote}.</span>
            )}
            {sum.warning && <span className="rule-warning">{sum.warning}</span>}
          </>
        ) : (
          <span className="muted">
            {weekState === 'loading'
              ? 'Replaying last week…'
              : weekState === 'missing'
                ? 'Last week can’t be replayed yet: BloomGauge on your Mac doesn’t keep it for switch rules yet.'
                : !home
                  ? 'Last week can be replayed once the Manager runs a model.'
                  : `Last week can’t be replayed without pay figures for ${homeName}.`}
          </span>
        )}
      </section>

      <div className="switch-rules-tabs" role="tablist" aria-label="Views">
        {TABS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            id={`switch-rules-tab-${id}`}
            aria-selected={tab === id}
            aria-controls={`switch-rules-panel-${id}`}
            onClick={() => {
              setTab(id);
              remember(id);
            }}
          >
            {label}
          </button>
        ))}
      </div>

      <div
        role="tabpanel"
        id={`switch-rules-panel-${tab}`}
        aria-labelledby={`switch-rules-tab-${tab}`}
        className="switch-rules-panel"
      >
        {tab === 'rules' && (
          <div className="switch-rules-list">
            <ZoneKey markers manager={spike} home={homeName} vs={zoneVs} />
            {home && (
              <div className="rule-home">
                <div className="rule-row-title">
                  <i
                    className="rule-swatch"
                    style={{ background: modelColor(home) }}
                    aria-hidden="true"
                  />
                  <strong>{lbl.full(home)}</strong>
                  <span className="rule-home-chip">runs now</span>
                </div>
                <div className="rule-bar">
                  <ZoneBar
                    zones={curveZones(curves[home] ?? null, levels)}
                    pressure={homeModel?.pressureNow ?? null}
                    usual={homeModel?.usual ?? null}
                    source="Macs like yours"
                  />
                  <ZoneTicks />
                  <p className="rule-bar-values">
                    {markValues(
                      homeModel?.pressureNow ?? null,
                      homeModel?.usual ?? null,
                    )}
                  </p>
                </div>
                <p>
                  {homeModel?.pressureNow != null
                    ? `Load ${pressureText(homeModel.pressureNow)}`
                    : 'no reading now'}
                  {homeModel?.pressureNow != null &&
                  homeModel.usual != null &&
                  homeModel.usual > 0
                    ? ` · ${timesUsual(homeModel.pressureNow / homeModel.usual)}`
                    : ''}
                  {homeNowPay != null ? (
                    <>
                      {' · '}
                      <strong>{perHour(homeNowPay)}</strong> at this load{' '}
                      <OtherFigureTag kind="curve" />
                    </>
                  ) : null}
                </p>
              </div>
            )}
            {!ruleModels.length && (
              <div className="empty">
                No other models to switch to yet. Download one in Darkbloom’s
                model list to set a rule for it.
              </div>
            )}
            {mobile ? (
              <>
                {chips}
                {sel && rowFor(sel)}
              </>
            ) : (
              ids.map(rowFor)
            )}
          </div>
        )}
        {tab === 'curves' && sel && selRule && home && (
          <SwitchRulesCurves
            models={ids}
            home={home}
            curves={curves}
            homeUsd={T}
            homeBand={homeBand}
            selected={sel}
            onSelect={setSelected}
            rule={selRule}
            onRule={(patch) => onRule(sel, patch)}
            warnings={
              selModel && !blockers[sel]
                ? warningsFor({
                    rule: selRule,
                    name: lbl.short(sel),
                    home: homeName,
                    curve: curves[sel] ?? null,
                    homeUsd: T,
                    cost: curves[sel]
                      ? costFor(selModel.cost, view.costInputs, {
                          pay:
                            payAt(curves[sel], selRule.switchAt) ??
                            payAtClamped(curves[sel]!, selRule.switchAt),
                          homePay: T ?? 0,
                          pressure: selRule.switchAt,
                          homePressure: homeModel?.pressureNow ?? null,
                        }).total
                      : null,
                    sim: simFor(sel, selRule),
                    mode,
                    managerPoint: spike ? selModel.managerPoint : null,
                    failureChance: selModel.cost.failureChance,
                    darkMinutes: view.costInputs.darkMinutes,
                    tripsPerDay:
                      ctx?.tripsPerDay ?? view.budget.voluntaryPerDay,
                  })
                : []
            }
            name={lbl.short}
            full={lbl.full}
            locked={locked || !!blockers[sel]}
          />
        )}
        {tab === 'curves' && (!sel || !home) && (
          <div className="empty">No models to compare yet.</div>
        )}
        {tab === 'week' &&
          (sum && ctx && home ? (
            <SwitchRulesWeek
              sum={sum}
              plan={plan}
              onPlan={setPlan}
              home={home}
              from={week!.from}
              step={ctx.step}
              day={ctx.day}
              name={lbl.short}
              managerLabel={managerLabel}
              blockHours={mobile ? 6 : 1}
              scales={scales}
              priced={Object.keys(ctx.pay)}
            />
          ) : (
            <div className="empty">
              {weekState === 'loading'
                ? 'Replaying last week…'
                : 'Last week can’t be replayed yet.'}
            </div>
          ))}
      </div>

      <div className="switch-rules-actions">
        <Button disabled={locked || !changed} onClick={() => void save()}>
          {saving && <LoaderCircle className="spin" />}
          Save rules
        </Button>
        {/* No button for the Manager's points: they went with the demand-spike lane
            (native/switch_rules.py managerLanes.spike is False; polish 1.62). Trying a model
            is on Control › Now, the tab beside this one. */}
        <span className="switch-rules-saved" role="status">
          {saved || (changed ? 'Not saved yet.' : '')}
        </span>
      </div>
      {cut.length > 0 && (
        <p className="rule-warning" role="status">
          BloomGauge keeps at most {MAX_RULES} rules, so{' '}
          {cut.map(lbl.short).join(', ')}{' '}
          {cut.length === 1 ? 'isn’t' : 'aren’t'} saved (rules that are on are
          kept first).
        </p>
      )}
      {conflict && (
        <div className="notice" role="alert">
          <span>
            These rules were changed somewhere else (on your phone or the Mac)
            since you opened them. Your edits are still here: Save rules again
            to keep them.
          </span>{' '}
          <Button
            variant="outline"
            onClick={() => {
              setDraft(null);
              setConflict(false);
            }}
          >
            Show the saved rules
          </Button>
        </div>
      )}
      {saveError && (
        <p className="notice" role="alert">
          {saveError}
        </p>
      )}
      {loadError && (
        <p className="footnote" role="status">
          {loadError}
        </p>
      )}
      <p className="footnote switch-rules-foot">
        Pay figures are estimates from Macs with each model loaded (Macs like
        yours where enough of them report it), at list price, request pay only
        {unadjusted ? ', not yet adjusted for time unloaded' : ''}. Last week
        replays this Mac’s own readings of network demand
        {spike
          ? '; “Manager alone” approximates the Manager’s demand-spike lane'
          : ''}
        . Rules apply to this Mac only, never change Darkbloom’s own model
        list, and every switch still waits for memory, downloads, long
        requests and Autopilot.
      </p>
      </>
      )}
    </section>
  );
}
