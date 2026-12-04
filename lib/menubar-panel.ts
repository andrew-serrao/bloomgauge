// The menu bar panel's page (1.62, Andrew Oct 16: "click on the flower", earnings, the model,
// the mode, Stop and Restart; native/menubar_panel.py is its one new read). Pure: the page
// (components/dashboard/menubar-panel.tsx) reads, draws and sends; nothing here fetches.
//
// Nothing is decided here that Control > Now does not decide. Every control is the app's own:
// the same reads (GET /api/model-control, /api/optimizer/control, /api/autopilot,
// /api/model-insights), the same words (lib/mode-confirm.ts confirmText) and the same requests
// (confirm-mode, end-trial, restart-darkbloom, provider-stop, Autopilot's Join), so the panel can
// never do what the app would refuse. A tap only PREVIEWS; one Confirm sends.

import type { WorkingLine } from './working-line';
import { readNetworkCounts, type NetworkCounts } from './network-counts';
import {
  autopilotRefusal,
  joinRequest,
  refusalLine,
  type AutopilotView,
} from './autopilot';
import {
  cachePermissionOpen,
  cachePermissionOpenKey,
} from './cache-permission';
import {
  manualBlocker,
  manualControlFresh,
  manualRequestKey,
  manualRequestObserved,
  readManualRequest,
  readRefusal,
  trialCountdown,
  type ManualControl,
} from './manual-control';
import {
  HELD_SOURCES,
  confirmText,
  estimateText,
  estimateSourceText,
  managerConfirmBody,
  manualConfirmBody,
  startPreview,
  type Applied,
  type ConfirmLine,
  type EstimateState,
  type Mode59,
  type Preview,
} from './mode-confirm';
import { startBlocker, startModel, startRequest } from './darkbloom-start';
import { distinctLabels, modelLabel } from './model-label';
import {
  endTrialRequest,
  initialOptimizerModels,
  optimizerControlFresh,
  type OptimizerControlState,
} from './optimizer-control';
import {
  readManagerSummary,
  RECOMMENDED_SOURCE,
  RULE_KIND,
  TRIAL_KIND,
  withoutCircularHint,
  type ManagerSummary,
} from './optimizer-manager';
import { restartDarkbloomConfirmation } from './this-mac-actions';

// ---- The one new read: GET /api/menubar (native/menubar_panel.py) ----

export const PANEL_PATH = '/api/menubar';
/** The Overview's clock-hour windows the panel draws; 12 without a choice (Andrew, Oct 16). */
export const PANEL_WINDOWS = [6, 12, 24] as const;
export type PanelWindow = (typeof PANEL_WINDOWS)[number];
/** Where Overview keeps its bars window (lib/hourly-earnings.ts overviewHourlyKey), read from
 * the same browser storage the app window uses. */
export const HOURLY_KEY = 'bloom.overview-hourly.v1';

/** The bars' window: Overview's own choice when the panel can draw it (6, 12 or 24 hours),
 * else 12. */
export function panelWindow(raw: string | null | undefined): PanelWindow {
  const hours = Number(raw);
  return PANEL_WINDOWS.find((w) => w === hours) ?? 12;
}

export type GlanceIcon = 'plain' | 'alert' | 'problem' | 'paused';
const ICONS: readonly string[] = ['plain', 'alert', 'problem', 'paused'];
const STATES: readonly string[] = [
  'earning',
  'idle',
  'problem',
  'paused',
  'unknown',
  'serving',
];
/** The menu's own words for the state (native/menubar_glance.py), as the icon's menu shows them. */
export type PanelGlance = {
  state: string;
  icon: GlanceIcon;
  title: string;
  pace: string | null;
  today: string | null;
};
export type PanelBar = { at: number; usd: number | null };
export type PanelEarnings = {
  status: string;
  /** Overview's Today: confirmed money since local midnight. */
  today: number | null;
  /** What Darkbloom last confirmed can be withdrawn. */
  balance: number | null;
  /** Now: the steady 30-minute $/h (null without a live reading). */
  rate: number | null;
  /** The clock hour under way (the last bar's start). */
  hour: number | null;
  bars: PanelBar[];
};
export type PanelRead = {
  at: number;
  glance: PanelGlance | null;
  /** A request in flight (provider.servingNow's few fields, lib/working-line.ts), else null. */
  working: unknown;
  earnings: PanelEarnings;
  /** What this Mac's shared data feeds (lib/network-counts.ts), else null. */
  network: NetworkCounts | null;
};

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const orNull = (v: unknown, ok: (x: unknown) => boolean) => v == null || ok(v);
const text = (v: unknown): v is string => typeof v === 'string';

/** The reply of GET /api/menubar, or null when it isn't a complete one (the page then keeps
 * what it had; it never draws a half answer). */
export function readPanel(value: unknown): PanelRead | null {
  if (!record(value) || !finite(value.at)) return null;
  const g = value.glance;
  if (
    g != null &&
    !(
      record(g) &&
      text(g.state) &&
      STATES.includes(g.state) &&
      text(g.icon) &&
      ICONS.includes(g.icon) &&
      text(g.title) &&
      orNull(g.pace, text) &&
      orNull(g.today, text)
    )
  )
    return null;
  const e = value.earnings;
  if (
    !record(e) ||
    !text(e.status) ||
    !(['today', 'balance', 'rate', 'hour'] as const).every((k) =>
      orNull(e[k], finite),
    ) ||
    !Array.isArray(e.bars) ||
    e.bars.length > 24 ||
    !e.bars.every((b) => record(b) && finite(b.at) && orNull(b.usd, finite))
  )
    return null;
  return {
    at: value.at,
    working: value.working ?? null,
    network: readNetworkCounts(value.network),
    glance: g
      ? {
          state: (g as PanelGlance).state,
          icon: (g as PanelGlance).icon,
          title: (g as PanelGlance).title,
          pace: ((g as PanelGlance).pace as string | null) ?? null,
          today: ((g as PanelGlance).today as string | null) ?? null,
        }
      : null,
    earnings: {
      status: e.status as string,
      today: (e.today as number | null) ?? null,
      balance: (e.balance as number | null) ?? null,
      rate: (e.rate as number | null) ?? null,
      hour: (e.hour as number | null) ?? null,
      bars: (e.bars as PanelBar[]).map((b) => ({
        at: b.at,
        usd: b.usd ?? null,
      })),
    },
  };
}

// ---- Money, Now and the bars ----

const cents = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const small = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumSignificantDigits: 2,
  maximumSignificantDigits: 2,
});
/** The dashboard's one money format (components/dashboard/shared.tsx money, which this page
 * can't import: it carries the charts): cents from $0.10 up, two significant digits below
 * ($0.061, $0.0034), so a small amount never reads as $0.00. */
export const money = (n: number | null | undefined) =>
  n == null || !Number.isFinite(n)
    ? '—'
    : n === 0 || Math.abs(n) >= 0.1
      ? cents.format(n)
      : small.format(n);

const centsPerHour = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
/** Now as the Pulse writes it: cents with two decimals by default ("9.70¢/h"), or dollars when
 * the person chose that unit on Overview (lib/earnings-pulse.ts PaceUnit). */
export function nowText(
  rate: number | null | undefined,
  unit: 'cents' | 'dollars' = 'cents',
): string {
  if (rate == null || !Number.isFinite(rate)) return '—';
  return unit === 'dollars'
    ? `${money(rate)}/h`
    : `${centsPerHour.format(rate * 100)}¢/h`;
}

export type BarView = {
  at: number;
  usd: number | null;
  /** 0..1 of the tallest bar (0 for a gap: the ledger has no row for that hour). */
  ratio: number;
  current: boolean;
  /** "3 PM", "3:30 PM" on a half-hour clock, "This hour so far". */
  label: string;
  /** What a tap says: "3 PM · $0.12", "3 PM · no reading". */
  caption: string;
};

function hourLabel(at: number, locale?: string): string {
  const d = new Date(at * 1000);
  return d.toLocaleTimeString(locale, {
    hour: 'numeric',
    ...(d.getMinutes() ? { minute: '2-digit' } : {}),
  });
}

/** The bars as drawn: oldest first, the last one the hour under way. `at` is only used to know
 * which bar is the current one (the collector's `hour`). */
export function barsView(
  bars: readonly PanelBar[],
  hour: number | null,
  locale?: string,
): BarView[] {
  const max = bars.reduce((m, b) => Math.max(m, b.usd ?? 0), 0);
  return bars.map((b, i) => {
    const current = hour != null ? b.at === hour : i === bars.length - 1;
    const label = current ? 'This hour so far' : hourLabel(b.at, locale);
    return {
      at: b.at,
      usd: b.usd,
      ratio: b.usd != null && max > 0 ? Math.max(0, b.usd) / max : 0,
      current,
      label,
      caption: `${label} · ${b.usd == null ? 'no reading' : money(b.usd)}`,
    };
  });
}

// ---- What is applied now (the app's own derivation) ----

/** The models Darkbloom serves now (the snapshot's servingModels), else the current one
 * (components/dashboard/manual-models-menu.tsx servingSet, which this page can't import). */
export function servingSet(state: ManualControl | null): string[] {
  const listed = (state as { servingModels?: unknown } | null)?.servingModels;
  const ids = Array.isArray(listed)
    ? listed.filter((x): x is string => typeof x === 'string')
    : [];
  return ids.length ? ids : state?.currentModel ? [state.currentModel] : [];
}

/** One name per model: Darkbloom's catalog name when the page has seen it, a pair joined
 * (components/dashboard/shared.tsx shortModel). */
export function modelName(id: string): string {
  if (id.startsWith('@combo:')) {
    try {
      const models: unknown = JSON.parse(id.slice(7));
      if (
        Array.isArray(models) &&
        models.length === 2 &&
        models.every((m) => typeof m === 'string' && !m.startsWith('@combo:'))
      )
        return models.map(modelName).join(' + ');
    } catch {
      /* An id the page can't read stays as it is. */
    }
  }
  return id === 'base_reward' ? 'Base reward' : modelLabel(id);
}

export type PanelKind = 'starting' | 'setup' | 'stopped' | 'ready';

export type AppliedState = {
  /** The mode on now. */
  mode: Mode59;
  applied: Applied;
  /** The control status is missing or too old to act on. */
  stale: boolean;
  summary: ManagerSummary | null;
};

/** What is applied now, as optimizer-control.tsx derives it (applied59 and `applied`): a pin
 * reads as Manual, a Change-model trip on its way as the Manager. The Manager's 3-second
 * summary is the only manager fact the panel reads (it needs no 30-second view). */
export function appliedOf(
  control: OptimizerControlState | null,
  manual: ManualControl | null,
  autopilot: AutopilotView | null,
  now: number,
): AppliedState {
  const stale = !optimizerControlFresh(control, now);
  const summary = !stale ? readManagerSummary(control?.manager) : null;
  const isOn = control?.automatic.mode === 'on';
  const pick = !isOn && !stale ? (summary?.pick ?? null) : null;
  const pinned = isOn && !!summary?.pinned;
  const managerOn = isOn && !pinned;
  const mode: Mode59 = autopilot?.enrolled
    ? 'autopilot'
    : managerOn || (!!pick && summary?.pickTrialHours != null)
      ? 'manager'
      : 'manual';
  const canEnable =
    !!control?.automatic.canEnable &&
    (control.hasSavedPlan ||
      (control.firstPlan && initialOptimizerModels(control).length >= 1));
  const applied: Applied = {
    mode,
    serving: manual
      ? servingSet(manual)
      : control?.currentModel
        ? [control.currentModel]
        : [],
    running: manual
      ? manual.providerControl.status !== 'stopped'
      : !!control?.providerRunning,
    home: summary?.home ?? null,
    following: summary?.homeSource === RECOMMENDED_SOURCE,
    held: HELD_SOURCES.includes(summary?.homeSource ?? ''),
    takeover: !isOn ? (control?.automatic.takeover?.target ?? null) : null,
    enrolled: !!autopilot?.enrolled,
    canJoin: !!autopilot?.canJoin && !autopilot.joinNote,
    firstPlan: !!control?.firstPlan,
    managerBlock:
      !isOn && control && !stale && !canEnable
        ? withoutCircularHint(control.automatic.detail) ||
          'The Manager can’t start now.'
        : null,
    pickClears: control?.automatic.blocker?.code === 'wider-list',
    current: control?.currentModel ?? null,
    // A trial or a switch-rule trip you can end: the home's row then goes back to it, as
    // Control > Now's Change model does (optimizer-control.tsx's `endable`).
    endable: !!trialOf(control, summary) || ruleTripOn(control, summary),
  };
  return { mode, applied, stale, summary };
}

/** A reading this old, with nothing newer, is not drawn: the panel reads as starting again. */
export const STALE_SECONDS = 30;

/** Which panel to draw: nothing current yet (starting, or the service stopped answering),
 * Darkbloom not set up, stopped, or the full one. `staleAfter`: how old a reading may be and
 * still be drawn (the page widens it for the moment after the panel opens, so last time's
 * numbers stand until the first new read lands instead of flashing "starting"). */
export function panelKind(
  read: PanelRead | null,
  manual: ManualControl | null,
  now: number = Date.now() / 1000,
  staleAfter: number = STALE_SECONDS,
): PanelKind {
  const current = (at: number | undefined) =>
    at != null && now - at <= staleAfter;
  const m = manual && current(manual.at) ? manual : null;
  if (!(read && current(read.at)) && !m) return 'starting';
  const status = m?.providerControl.status;
  if (status === 'unavailable') return 'setup';
  if (status === 'stopped') return 'stopped';
  return 'ready';
}

// ---- Trials ----
/** A trip a switch rule started and still runs on the model serving now (optimizer-control.tsx's
 * ruleTrip). The panel does not show it as a trial; it only lets the home's row end it. */
function ruleTripOn(
  control: OptimizerControlState | null,
  summary: ManagerSummary | null,
): boolean {
  const ex = summary?.active ? summary.excursion : null;
  const current = control?.currentModel ?? null;
  return (
    !!ex && ex.kind === RULE_KIND && !(current && ex.target !== current)
  );
}


export type TrialView = {
  model: string;
  /** Where it goes back to. */
  home: string | null;
  /** When it goes back (epoch seconds); null: until you end it. */
  until: number | null;
  /** Going back already (End was tapped, or its time is up). */
  ending: boolean;
  /** Its switch is still under way. */
  starting: boolean;
};

/** Your trial, with the Manager on (its excursion of kind manual-trial) or off (the control
 * status's manualTrial): optimizer-control.tsx's trial and manualTrial banners. A trip a switch
 * rule started is not shown as one: it ends by its own rule. */
export function trialOf(
  control: OptimizerControlState | null,
  summary: ManagerSummary | null,
): TrialView | null {
  if (!control) return null;
  const current = control.currentModel ?? null;
  const ex = summary?.active ? summary.excursion : null;
  if (ex && ex.kind === TRIAL_KIND && !(current && ex.target !== current))
    return {
      model: ex.target,
      home: ex.from ?? summary!.home,
      until: ex.until ?? null,
      ending: !!ex.endReason,
      starting: false,
    };
  const t = control.manualTrial;
  if (!t) return null;
  const started = t.startedAt != null;
  if (started && current && current !== t.model) return null;
  return {
    model: t.model,
    home: t.from ?? null,
    until: t.until ?? null,
    ending: !!t.ended,
    starting: !started,
  };
}

/** The header's second line during a trial. */
export function trialText(
  trial: TrialView,
  name: (id: string) => string,
  now: number,
): string {
  const home = trial.home ? name(trial.home) : 'home';
  if (trial.ending) return `${name(trial.model)} · going back to ${home}`;
  if (trial.starting) return `Switching for a trial · back to ${home} after`;
  return trial.until != null
    ? `${name(trial.model)} · back to ${home} in ${trialCountdown(trial.until, now)}`
    : `${name(trial.model)} · until you end it`;
}

// ---- The header ----

export type Tone = 'ok' | 'gold' | 'red' | 'work' | 'off';

/** The dot's tone from the menu's own state word (native/menubar_glance.py STATES). */
export function toneOf(glance: PanelGlance | null, switching: boolean): Tone {
  if (switching) return 'work';
  switch (glance?.state) {
    case 'earning':
    case 'serving':
      return 'ok';
    case 'idle':
      return 'gold';
    case 'problem':
      return 'red';
    default:
      return 'off';
  }
}

export type Header = { head: string; sub: string; tone: Tone };

export function headerOf({
  kind,
  glance,
  switching,
  liveHead,
  serving,
  trial,
  working = null,
  name,
  now,
}: {
  kind: PanelKind;
  glance: PanelGlance | null;
  /** A switch is running or going back (the switch readout is live). */
  switching: boolean;
  /** Its word ("Switching", "Going back"); the menu has none of its own for it. */
  liveHead?: string;
  serving: readonly string[];
  trial: TrialView | null;
  /** A request in flight (lib/working-line.ts): its line replaces the model names under the head. */
  working?: WorkingLine | null;
  name: (id: string) => string;
  now: number;
}): Header {
  if (kind === 'starting')
    return {
      head: 'Starting BloomGauge…',
      sub: 'Earnings appear in a moment',
      tone: 'off',
    };
  if (kind === 'setup')
    return {
      head: glance?.title || 'Darkbloom isn’t set up yet',
      sub: 'Setup happens in the app',
      tone: 'off',
    };
  const head = glance?.title || 'Checking…';
  if (kind === 'stopped') return { head, sub: '', tone: toneOf(glance, false) };
  return {
    head: switching ? (liveHead ?? 'Switching') : head,
    sub: switching
      ? (working?.title ?? '')
      : trial
        ? trialText(trial, name, now)
        : working
          ? working.title
          : serving.map(name).join(' + '),
    tone: toneOf(glance, switching),
  };
}

// ---- The model list ----

export type ModelRow = {
  id: string;
  name: string;
  /** Darkbloom serves it now. */
  on: boolean;
  /** The model the Manager runs (with the Manager on): its chip says why (chipText). */
  home: boolean;
  /** Why it can't be picked (Darkbloom says it is unavailable here), else null. */
  blocked: string | null;
  /** "≈ $0.097/h", "not enough data", or '' while the first answer is on its way. */
  estimate: string;
};

/** The chip on the Manager's model: your pick, Recommended, or the Manager's own choice. */
export const chipText = (applied: Applied): string =>
  applied.held ? 'Your pick' : applied.following ? 'Recommended' : 'Manager';

/** The models Manual's menu lists: downloaded, not retired. */
export const listedModels = (manual: ManualControl | null) =>
  (manual?.models ?? []).filter((m) => m.downloaded !== false && !m.retired);

/** The rows Manual's menu lists, each with its estimate. Two models that would read the same
 * keep their quantization (distinctLabels): a tester, Nov 11, saw two "Gemma 4 26B" rows, ticked
 * gemma-4-26b (no paid work on any sharing Mac since Nov 3) and not gemma-4-26b-qat-4bit. */
export function modelRows(
  manual: ManualControl | null,
  applied: Applied,
  estimates: EstimateState,
  name: (id: string) => string = modelName,
): ModelRow[] {
  const listed = listedModels(manual);
  const label = distinctLabels(listed.map((m) => m.id), name);
  return listed.map((m) => ({
    id: m.id,
    name: label(m.id),
    on: applied.serving.includes(m.id),
    home: applied.mode === 'manager' && applied.home === m.id,
    blocked: m.available ? null : m.reason || 'Unavailable',
    estimate: m.available
      ? [estimateText(estimates, [m.id]), estimateSourceText(estimates, m.id)]
          .filter(Boolean)
          .join(' · ')
      : '',
  }));
}

/** A switch or command is under way: picks wait (lib/manual-control manualBlocker's busy test,
 * components/dashboard/manual-models-menu.tsx manualBusy). */
export function busyNow(manual: ManualControl | null): boolean {
  const result = manual?.selectionResult;
  return (
    !!manual &&
    (manual.switching ||
      !!manual.providerControl.operationPending ||
      !!manual.queuedModel ||
      (!!result && ['queued', 'working'].includes(result.status)))
  );
}

// ---- What a tap asks, and what Confirm sends ----

/** What the person tapped. One at a time: the Confirm bar shows it, one Confirm sends it. */
export type Ask =
  | { kind: 'model'; id: string }
  | { kind: 'mode'; mode: Mode59 }
  | { kind: 'start'; id: string }
  | { kind: 'stop' }
  | { kind: 'restart' };

export type AskContext = {
  applied: Applied;
  control: OptimizerControlState | null;
  manual: ManualControl | null;
  now: number;
  name: (id: string) => string;
  /** What holds Stop that the status does not say (stopHold); none when left out. */
  hold?: StopHold;
};

/** The Manual model controls keep Stop locked while an earlier request of theirs is unconfirmed
 * (its record stays in the page's storage until the status shows it) or their macOS permission
 * dialog is open (components/dashboard/manual-model.tsx `locked`). The panel shares that storage,
 * so it keeps the same two locks and Stop is never readier here than there. */
export type StopHold = 'unconfirmed' | 'permission' | null;
export const UNCONFIRMED_TEXT =
  'An earlier change is unconfirmed. Open BloomGauge to check it.';
export const PERMISSION_TEXT =
  'Finish the macOS permission dialog in BloomGauge first.';

/** `read`: the page's storage by key (null when it has none or cannot be read). */
export function stopHold(
  read: (key: string) => string | null,
  manual: ManualControl | null,
  nowMs: number,
): StopHold {
  const saved = readManualRequest(read(manualRequestKey));
  // A record the status already shows is settled, whether or not the app's window has cleared it.
  if (saved && !(manual && manualRequestObserved(manual, saved)))
    return 'unconfirmed';
  return cachePermissionOpen(read(cachePermissionOpenKey), nowMs)
    ? 'permission'
    : null;
}

/** The page's own words where the app asks for something the panel can't do. */
export const FIRST_MANAGER =
  'The Manager’s first start happens in BloomGauge. Open it to turn the Manager on.';
export const STOP_TEXT =
  'Stop earning on this Mac? Stops Darkbloom and pauses automatic switching. Active requests may be interrupted.';

/** The Preview an ask is, as Control > Now's tap would make it: a model under Manual is a
 * pick; under the Manager it is Run that model (your pick, kept); a mode is that mode's
 * preview. null: not a mode or model ask. */
export function previewOf(ask: Ask, applied: Applied): Preview | null {
  switch (ask.kind) {
    case 'model':
      return applied.mode === 'manager'
        ? ask.id === applied.home
          ? // the way back from a trip you can end, else the Manager's own model: no change
            { ...startPreview('manager', applied), change: applied.endable ? ask.id : '' }
          : { ...startPreview('manager', applied), run: ask.id }
        : { ...startPreview('manual', applied), picks: [ask.id] };
    case 'mode':
      return startPreview(ask.mode, applied);
    default:
      return null;
  }
}

/** The one model Restart Darkbloom restarts: what Darkbloom reports, else the current one. */
export function restartModel(manual: ManualControl | null): string | null {
  return manual?.providerControl.model ?? manual?.currentModel ?? null;
}

/** The Confirm bar's line for an ask, or null when it changes nothing (no bar). `ready: false`:
 * shown, Confirm off. */
export function lineOf(ask: Ask, c: AskContext): ConfirmLine {
  const fresh = !!c.control && optimizerControlFresh(c.control, c.now);
  const current = manualControlFresh(c.manual, c.now);
  if (ask.kind === 'stop') {
    const p = c.manual?.providerControl;
    // Held as the Manual model controls hold it: shown with the reason, Confirm off.
    if (c.hold)
      return {
        text: c.hold === 'permission' ? PERMISSION_TEXT : UNCONFIRMED_TEXT,
        ready: false,
      };
    return {
      text: STOP_TEXT,
      ready:
        current &&
        !!p &&
        p.status === 'running' &&
        p.canStop &&
        !busyNow(c.manual),
    };
  }
  if (ask.kind === 'start') {
    // The model controls' Start (lib/darkbloom-start.ts): Darkbloom comes back with its own saved
    // model and the Manager stays as it was (Nov 6; before, this was a Manual pick that turned
    // the Manager off).
    const p = c.manual?.providerControl;
    const blocker = startBlocker(c.manual);
    if (blocker) return { text: blocker, ready: false };
    const model = startModel(c.manual);
    return {
      text: `Start Darkbloom${model ? ` with ${c.name(model)}` : ''}: a few minutes before work.`,
      ready:
        current &&
        p?.status === 'stopped' &&
        !!p.canStart &&
        !busyNow(c.manual),
    };
  }
  if (ask.kind === 'restart') {
    const model = restartModel(c.manual);
    const p = c.manual?.providerControl;
    return {
      text: restartDarkbloomConfirmation(model ? c.name(model) : 'this Mac'),
      ready:
        current && !!model && p?.status === 'running' && !busyNow(c.manual),
    };
  }
  const preview = previewOf(ask, c.applied);
  if (!preview) return null;
  if (ask.kind === 'mode' && ask.mode === 'autopilot' && !c.applied.canJoin)
    return null;
  // The Manager's first On has its own introduction in the app.
  if (
    ask.kind === 'mode' &&
    ask.mode === 'manager' &&
    c.applied.mode !== 'manager' &&
    c.applied.firstPlan
  )
    return { text: FIRST_MANAGER, ready: false };
  const line = confirmText(c.applied, preview, c.name);
  if (!line) return null;
  if (!fresh) return { text: line.text, ready: false };
  if (ask.kind === 'model') {
    // The same check the model controls make before a switch.
    const blocker = manualBlocker(c.manual, ask.id, c.now);
    if (blocker) return { text: blocker, ready: false };
  }
  return {
    text: line.text,
    ready: line.ready,
    ...(line.note ? { note: line.note } : {}),
  };
}

export type PanelRequest = {
  path: string;
  /** The X-Bloom-Action header the Mac checks. */
  action: 'optimizer' | 'manual-model' | 'autopilot';
  body: Record<string, unknown>;
};

export const CONTROL_PATH = '/api/optimizer/control';
export const MODEL_PATH = '/api/model-control';
export const AUTOPILOT_PATH = '/api/autopilot';

/** The request Confirm sends for an ask (the app's own, byte for byte), or null when there is
 * nothing to send. */
export function requestOf(
  ask: Ask,
  c: AskContext,
  requestId: string,
): PanelRequest | null {
  if (ask.kind === 'stop') {
    const p = c.manual?.providerControl;
    if (!p) return null;
    return {
      path: MODEL_PATH,
      action: 'manual-model',
      body: {
        action: 'provider-stop',
        expectedProvider: p.version ?? '',
        requestId,
      },
    };
  }
  if (ask.kind === 'start')
    return c.manual
      ? {
          path: MODEL_PATH,
          action: 'manual-model',
          body: startRequest(c.manual, requestId),
        }
      : null;
  if (ask.kind === 'restart') {
    const model = restartModel(c.manual);
    return model
      ? {
          path: CONTROL_PATH,
          action: 'optimizer',
          body: { action: 'restart-darkbloom', requestId, model },
        }
      : null;
  }
  if (ask.kind === 'mode' && ask.mode === 'autopilot')
    return {
      path: AUTOPILOT_PATH,
      action: 'autopilot',
      body: joinRequest(requestId),
    };
  const preview = previewOf(ask, c.applied);
  if (!preview || !c.control) return null;
  const body =
    preview.mode === 'manual'
      ? manualConfirmBody({
          preview,
          requestId,
          expectedControl: c.control.controlVersion,
          expectedProvider: c.manual?.providerControl.version ?? '',
          expectedSession: c.manual?.session ?? '',
          verifyRuntime: !!c.manual?.models.some(
            (m) =>
              preview.picks.includes(m.id) && m.requiresRuntimeVerification,
          ),
        })
      : managerConfirmBody({
          applied: c.applied,
          preview,
          requestId,
          expectedControl: c.control.controlVersion,
          expectedProvider: c.control.providerVersion,
          firstPlan: null,
        });
  return { path: CONTROL_PATH, action: 'optimizer', body };
}

/** A refused request in the Mac app's words: Autopilot's own line when Autopilot owns the
 * models (nothing was sent), else the reason the Mac gave, else `fallback`. */
export function failureText(
  status: number,
  body: unknown,
  fallback: string,
): string {
  const refusal = autopilotRefusal(status, body);
  return refusal
    ? refusalLine(refusal)
    : withoutCircularHint(readRefusal(status, body, fallback).message);
}

/** A request whose answer never came (offline, timed out, a server error): the same ID may be
 * sent again, the Mac answers it from its receipt and never acts twice. */
export const LOST_TEXT = 'Interrupted. Try again; nothing is sent twice.';
export function isLost(error: unknown): boolean {
  return (
    !(error instanceof Error) ||
    ['AbortError', 'TimeoutError', 'TypeError', 'ServerError'].includes(
      error.name,
    )
  );
}

/** End trial: the same request the app's End trial button sends. */
export const endTrial = (requestId: string): PanelRequest => ({
  path: CONTROL_PATH,
  action: 'optimizer',
  body: { ...endTrialRequest(requestId) },
});

/** Re-check a model the memory check holds back: Control > Now's Refresh status. */
export const refreshRequest = (): PanelRequest => ({
  path: MODEL_PATH,
  action: 'manual-model',
  body: { action: 'refresh' },
});

/** An ask that changes nothing the Mac must be told: tapping what already runs. */
export function isNoop(ask: Ask, c: AskContext): boolean {
  if (ask.kind === 'stop' || ask.kind === 'restart' || ask.kind === 'start')
    return false;
  return lineOf(ask, c) === null;
}
