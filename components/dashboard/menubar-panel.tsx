'use client';
// The menu bar panel (1.62): the small window that opens under the flower in the menu bar
// (native/MenuBarPanel.swift hosts this page in a popover; menubar.html is its entry). Andrew,
// Oct 16: earnings at a glance, a quick model change, the mode, Stop and Restart, no BloomGauge
// window. Everything it reads and sends is the app's own (lib/menubar-panel.ts says how): the
// same reads, the same words, the same requests, so it can never do what Control > Now would
// refuse. A tap only previews; one Confirm sends.
//
// Closed, the panel adds nothing: the Swift side says when it is on screen, and nothing is read
// or ticks while it is not.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { readAutopilot, type AutopilotView } from '@/lib/autopilot';
import { startChartPolling } from '@/lib/chart-polling';
import { readStatusJSON } from '@/lib/connection-status';
import { paceUnitKey, readPaceUnit, type PaceUnit } from '@/lib/earnings-pulse';
import { validManualControl, type ManualControl } from '@/lib/manual-control';
import {
  HOURLY_KEY,
  LOST_TEXT,
  PANEL_PATH,
  STALE_SECONDS,
  appliedOf,
  barsView,
  busyNow,
  endTrial,
  failureText,
  headerOf,
  isLost,
  isNoop,
  lineOf,
  listedModels,
  modelName,
  chipText,
  modelRows,
  money,
  nowText,
  panelKind,
  panelWindow,
  readPanel,
  refreshRequest,
  requestOf,
  restartModel,
  stopHold,
  trialOf,
  AUTOPILOT_PATH,
  CONTROL_PATH,
  MODEL_PATH,
  type Ask,
  type AskContext,
  type PanelRead,
  type PanelRequest,
  type PanelWindow,
} from '@/lib/menubar-panel';
import { rememberModelNames } from '@/lib/model-label';
import {
  NO_ESTIMATES,
  estimatesFailed,
  estimatesRead,
  type ConfirmLine,
  type EstimateState,
  type Mode59,
} from '@/lib/mode-confirm';
import { readModelInsights } from '@/lib/model-insights';
import {
  validOptimizerControl,
  type OptimizerControlState,
} from '@/lib/optimizer-control';
import { withoutCircularHint } from '@/lib/optimizer-manager';
import {
  isLive,
  kindChip,
  macNow,
  readSwitchReadout,
  type LightState,
  type SwitchReadout,
} from '@/lib/switch-readout';
import { readingIsStale } from '@/lib/switch-readout-store';
import { switchSide, workingLine } from '@/lib/working-line';
import { menubarLine } from '@/lib/network-counts';
import { holdTogether, readoutStrip } from '@/lib/switch-readout-view';
import { BloomMark } from './bloom-mark';
import { startBlocker } from '@/lib/darkbloom-start';
import './menubar-panel.css';

// ---- The host: the popover in native/MenuBarPanel.swift, or a plain browser tab ----

type HostMessage =
  | { type: 'ready' }
  | { type: 'open' }
  | { type: 'menu' }
  | { type: 'close' }
  | { type: 'size'; height: number };

declare global {
  interface Window {
    webkit?: {
      messageHandlers?: {
        bloomMenubar?: { postMessage: (message: HostMessage) => void };
      };
    };
    bloomPanel?: { visible: (on: boolean) => void };
  }
}

const hostHandler = () => window.webkit?.messageHandlers?.bloomMenubar;

/** Say something to the Swift side. false: there is no host (a browser tab). */
function tell(message: HostMessage): boolean {
  try {
    const handler = hostHandler();
    if (!handler) return false;
    handler.postMessage(message);
    return true;
  } catch {
    return false;
  }
}

// Whether the panel is on screen. The Swift side says so on every open and close, because a web
// view inside a closed popover does not reliably report itself hidden; in a plain browser tab
// the page's own visibility is the answer. Hosted and not told yet: not visible.
let hostVisible: boolean | null = null;
const visibleWatchers = new Set<() => void>();
if (typeof window !== 'undefined')
  window.bloomPanel = {
    visible(on) {
      hostVisible = !!on;
      for (const watcher of visibleWatchers) watcher();
    },
  };
const visibleNow = () =>
  hostVisible ?? (hostHandler() ? false : !document.hidden);
function watchVisible(changed: () => void) {
  visibleWatchers.add(changed);
  document.addEventListener('visibilitychange', changed);
  return () => {
    visibleWatchers.delete(changed);
    document.removeEventListener('visibilitychange', changed);
  };
}
const usePanelVisible = () =>
  useSyncExternalStore(watchVisible, visibleNow, () => false);

// ---- Reads ----

type Readout = { value: SwitchReadout; receivedAtMs: number };

/** One read, repeated while the panel shows: one request at a time, a timeout, a back-off. */
const poll = (
  url: string,
  every: number,
  label: string,
  take: (value: unknown) => void,
) =>
  startChartPolling({
    issueContext: 'models',
    intervalMs: every,
    timeoutMs: 8000,
    // After a miss, look again within a second (then 2, 4, up to the interval), not after
    // the long back-off: a panel opened as the service restarts should fill in at once.
    retryMs: 1000,
    load: async (signal) =>
      readStatusJSON(await fetch(url, { cache: 'no-store', signal }), label),
    onValue: take,
    // A missed read keeps what the panel has; it reads as starting once that is too old.
    onError: () => {},
  });

/** The panel's reads, about every 5 s while it shows (2 s while a switch runs; Autopilot's
 * 15 s, as the app reads it). `tick` re-reads at once, after a request. */
function usePanelData(on: boolean, hours: PanelWindow, tick: number) {
  const [read, setRead] = useState<PanelRead | null>(null);
  const [manual, setManual] = useState<ManualControl | null>(null);
  const [readout, setReadout] = useState<Readout | null>(null);
  const [control, setControl] = useState<OptimizerControlState | null>(null);
  const [autopilot, setAutopilot] = useState<AutopilotView | null>(null);
  const fast = (!!readout && isLive(readout.value.kind)) || busyNow(manual);
  const working = autopilot?.command?.status === 'working';

  useEffect(() => {
    if (!on) return;
    let newest = 0;
    return poll(`${PANEL_PATH}?hours=${hours}`, 5000, 'Panel', (value) => {
      const next = readPanel(value);
      if (next && next.at >= newest) {
        newest = next.at;
        setRead(next);
      }
    });
  }, [on, hours, tick]);

  useEffect(() => {
    if (!on) return;
    let newest = 0;
    return poll(MODEL_PATH, fast ? 2000 : 5000, 'Model status', (value) => {
      if (!validManualControl(value) || value.at < newest) return;
      newest = value.at;
      rememberModelNames(value.models);
      setManual(value);
      const next = readSwitchReadout(
        (value as { switchReadout?: unknown }).switchReadout,
      );
      setReadout(next ? { value: next, receivedAtMs: Date.now() } : null);
    });
  }, [on, fast, tick]);

  useEffect(() => {
    if (!on) return;
    let newest = 0;
    return poll(CONTROL_PATH, fast ? 2000 : 5000, 'Controls', (value) => {
      if (!validOptimizerControl(value) || value.at < newest) return;
      newest = value.at;
      setControl(value);
    });
  }, [on, fast, tick]);

  useEffect(() => {
    if (!on) return;
    return poll(
      AUTOPILOT_PATH,
      working ? 2000 : 15000,
      'Autopilot',
      (value) => {
        const next = readAutopilot(value);
        if (next) setAutopilot(next);
      },
    );
  }, [on, working, tick]);

  return { read, manual, readout, control, autopilot };
}

/** ≈ $/h per model (GET /api/model-insights), once a minute while the panel shows: the same
 * read and the same words as the model controls (components/dashboard/mode-confirm-bar.tsx). */
function useEstimates(ids: readonly string[], on: boolean): EstimateState {
  const key = JSON.stringify([...new Set(ids)].sort().slice(0, 32));
  const [estimates, setEstimates] = useState<EstimateState>(NO_ESTIMATES);
  useEffect(() => {
    const models: string[] = JSON.parse(key);
    if (!on || !models.length) return;
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      timeoutMs: 20000,
      // A missed estimate read leaves the rows short, so look again soon, not in a minute.
      retryMs: 5000,
      load: async (signal) => {
        const params = new URLSearchParams({ timezone });
        for (const id of models) params.append('model', id);
        const response = await fetch(`/api/model-insights?${params}`, {
          cache: 'no-store',
          signal,
        });
        if (!response.ok) throw new Error('Estimates unavailable.');
        return readModelInsights(await response.json(), timezone, models);
      },
      onValue: (value) => setEstimates(estimatesRead(value.models)),
      // A failed read drops what was shown: "estimate unavailable", never a stale figure.
      onError: () => setEstimates(estimatesFailed()),
    });
  }, [key, on]);
  return estimates;
}

/** Seconds since the epoch, once a second while the panel shows: the clock every freshness
 * check and countdown reads. */
function useClock(on: boolean): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!on) return;
    setNow(Date.now() / 1000);
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [on]);
  return now;
}

function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // Optional storage.
  }
}

// ---- Requests ----

const FAILED = 'Couldn’t send that. Try again.';
/** Seconds after the panel opens that the last reading is still drawn while a new one loads. */
const OPEN_GRACE = 3;

/** The app's own POST (same headers, same 15 s limit). */
async function send(request: PanelRequest) {
  const response = await fetch(request.path, {
    method: 'POST',
    cache: 'no-store',
    signal: AbortSignal.timeout(15000),
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': request.action,
    },
    body: JSON.stringify(request.body),
  });
  const body: unknown = await response.json().catch(() => null);
  return { ok: response.ok, status: response.status, body };
}

// ---- Pieces ----

const MODES: readonly { mode: Mode59; label: string }[] = [
  { mode: 'manual', label: 'Manual' },
  { mode: 'manager', label: 'Manager' },
  { mode: 'autopilot', label: 'Autopilot' },
];

function MiniDots({ states }: { states: readonly LightState[] }) {
  return (
    <div className="mb-mini" aria-hidden="true">
      {states.map((state, i) => (
        <span key={i} className="mb-mini-cell">
          {i > 0 && <u data-s={states[i - 1] === 'ok' ? 'ok' : ''} />}
          <i data-s={state} />
        </span>
      ))}
    </div>
  );
}

/** What Confirm will do, with Cancel and Confirm. A pick the model checks hold back says why
 * and offers "Check again" (Control > Now's Re-check) in Cancel's place. */
function ConfirmBar({
  line,
  busy,
  error,
  checkable,
  onCancel,
  onConfirm,
  onCheck,
}: {
  line: NonNullable<ConfirmLine>;
  busy: boolean;
  error: string;
  checkable: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  onCheck: () => void;
}) {
  // The bar opens under the button just tapped, which may be at the bottom of a tall panel.
  const self = useRef<HTMLDivElement>(null);
  useEffect(() => {
    self.current?.scrollIntoView?.({ block: 'nearest' });
  }, []);
  return (
    <div
      className="mb-confirm"
      role="group"
      aria-label="Confirm the change"
      ref={self}
    >
      <p role="status">{line.text}</p>
      {line.note && <p className="mb-note">{line.note}</p>}
      {error && (
        <p className="mb-err" role="alert">
          {error}
        </p>
      )}
      <div className="mb-two">
        {checkable && !line.ready ? (
          <button
            type="button"
            className="mb-btn"
            disabled={busy}
            onClick={onCheck}
          >
            Check again
          </button>
        ) : (
          <button
            type="button"
            className="mb-btn"
            disabled={busy}
            onClick={onCancel}
          >
            Cancel
          </button>
        )}
        <button
          type="button"
          className="mb-btn primary"
          disabled={busy || !line.ready}
          onClick={onConfirm}
        >
          {busy ? (
            <>
              <span className="mb-spin" aria-hidden="true" />
              Confirming…
            </>
          ) : (
            'Confirm'
          )}
        </button>
      </div>
    </div>
  );
}

// ---- The panel ----

export function MenubarPanel() {
  const visible = usePanelVisible();
  const now = useClock(visible);
  const [hours, setHours] = useState<PanelWindow>(12);
  const [unit, setUnit] = useState<PaceUnit>('cents');
  const [tick, setTick] = useState(0);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState<number | null>(null);
  // When the panel last opened (set while rendering, so there is no frame of the old state).
  const [shown, setShown] = useState({ visible: false, at: 0 });
  if (shown.visible !== visible)
    setShown({ visible, at: visible ? Date.now() / 1000 : shown.at });
  // A lost reply: Confirm again sends the same request ID (the Mac answers, never acts twice).
  const retry = useRef<{ key: string; id: string } | null>(null);
  const pending = useRef(false);
  const inner = useRef<HTMLDivElement>(null);

  // What the Overview chose (its bars window, its Now unit), read each time the panel opens;
  // closing it drops a half-made choice.
  useEffect(() => {
    if (!visible) {
      setAsk(null);
      setError('');
      setPicked(null);
      return;
    }
    setHours(panelWindow(stored(HOURLY_KEY)));
    setUnit(readPaceUnit(stored(paceUnitKey)));
  }, [visible]);

  const { read, manual, readout, control, autopilot } = usePanelData(
    visible,
    hours,
    tick,
  );
  // For OPEN_GRACE seconds after opening, last time's reading stands until a new one lands.
  const staleAfter = now - shown.at < OPEN_GRACE ? Infinity : STALE_SECONDS;
  const kind = panelKind(read, manual, now, staleAfter);
  const current = read && now - read.at <= staleAfter ? read : null;
  const { applied, stale, summary } = appliedOf(
    control,
    manual,
    autopilot,
    now,
  );
  const trial = control && !stale ? trialOf(control, summary) : null;
  const readoutOk =
    !!readout && !readingIsStale(readout.receivedAtMs, Date.now());
  const live = readoutOk
    ? isLive(readout.value.kind)
    : !readout && !!manual?.switching;
  const strip = readoutOk
    ? readoutStrip(
        readout.value,
        macNow(readout.value, readout.receivedAtMs, Date.now()),
        { name: modelName },
      )
    : null;
  const working = workingLine(
    current?.working,
    switchSide(readoutOk ? readout.value : null, modelName),
    now,
  );
  const header = headerOf({
    kind,
    glance: current?.glance ?? null,
    switching: live,
    liveHead: readoutOk ? kindChip(readout.value.kind).chip : undefined,
    serving: applied.serving,
    trial,
    working,
    name: modelName,
    now,
  });
  const estimates = useEstimates(
    listedModels(manual)
      .filter((m) => m.available)
      .map((m) => m.id),
    visible && kind === 'ready',
  );
  const rows = kind === 'ready' ? modelRows(manual, applied, estimates) : [];

  // What the Manual model controls hold Stop for (an unconfirmed request, their macOS dialog),
  // read from the storage they write; the clock's tick keeps it current while the panel shows.
  const context: AskContext = {
    applied,
    control,
    manual,
    now,
    name: modelName,
    hold: visible ? stopHold(stored, manual, now * 1000) : null,
  };
  const line = ask ? lineOf(ask, context) : null;
  // What the ask was about changed under it (it is the mode now, say): the bar goes.
  useEffect(() => {
    if (ask && !line && !busy) setAsk(null);
  });
  const waiting = busy || live || busyNow(manual);
  const checkable = !!ask && (ask.kind === 'model' || ask.kind === 'start');

  const choose = (next: Ask) => {
    if (pending.current) return;
    setError('');
    setAsk(
      isNoop(next, context) || JSON.stringify(ask) === JSON.stringify(next)
        ? null
        : next,
    );
  };

  async function act(job: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      await job();
    } catch (failure) {
      setError(
        isLost(failure)
          ? LOST_TEXT
          : withoutCircularHint(
              failure instanceof Error ? failure.message : '',
            ) || FAILED,
      );
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const confirm = () =>
    act(async () => {
      if (!ask) return;
      const c = {
        ...context,
        now: Date.now() / 1000,
        hold: stopHold(stored, manual, Date.now()),
      };
      if (!lineOf(ask, c)?.ready) return;
      const key = JSON.stringify(ask);
      const requestId =
        retry.current?.key === key ? retry.current.id : crypto.randomUUID();
      retry.current = { key, id: requestId };
      const request = requestOf(ask, c, requestId);
      if (!request) return;
      const reply = await send(request);
      if (!reply.ok) {
        // Refused: nothing changed, so a new choice gets a new ID.
        if (reply.status < 500) retry.current = null;
        setError(failureText(reply.status, reply.body, FAILED));
        return;
      }
      retry.current = null;
      setAsk(null);
      setTick((n) => n + 1);
    });
  const checkAgain = () =>
    act(async () => {
      const reply = await send(refreshRequest());
      if (!reply.ok) throw new Error('Can’t re-check yet.');
      setTick((n) => n + 1);
    });
  const endTheTrial = () =>
    act(async () => {
      if (stale) return;
      const reply = await send(endTrial(crypto.randomUUID()));
      if (!reply.ok) {
        setError(
          failureText(
            reply.status,
            reply.body,
            'Couldn’t end the trial. Try again.',
          ),
        );
        return;
      }
      setTick((n) => n + 1);
    });
  const openApp = () => {
    if (!tell({ type: 'open' })) window.location.assign('/');
  };

  // Escape: the Confirm bar first, then the panel. The page handles the key either way, so it is
  // not passed on: an Escape left unhandled reaches the popover, which closes on it by itself and
  // would take the panel with it when only the Confirm bar was meant to go.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      if (ask && !pending.current) {
        setAsk(null);
        setError('');
      } else tell({ type: 'close' });
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [ask]);

  // The Swift side sizes the popover to the content.
  useEffect(() => {
    tell({ type: 'ready' });
  }, []);
  useEffect(() => {
    const el = inner.current;
    if (!el || !hostHandler()) return;
    let last = 0;
    let frame = 0;
    const report = () => {
      frame = 0;
      const height = Math.ceil(el.getBoundingClientRect().height);
      if (height > 0 && height !== last) {
        last = height;
        tell({ type: 'size', height });
      }
    };
    const watcher = new ResizeObserver(() => {
      if (!frame) frame = requestAnimationFrame(report);
    });
    watcher.observe(el);
    report();
    return () => {
      watcher.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [visible]);

  const earnings = current?.earnings;
  const bars = earnings ? barsView(earnings.bars, earnings.hour) : [];
  const startId = restartModel(manual);
  const showControls = kind === 'ready' && !!manual;
  const bar = (on: boolean) =>
    on && ask && line ? (
      <ConfirmBar
        line={line}
        busy={busy}
        error={error}
        checkable={checkable}
        onCancel={() => {
          setAsk(null);
          setError('');
        }}
        onConfirm={confirm}
        onCheck={checkAgain}
      />
    ) : null;

  return (
    <div className="mb" role="dialog" aria-label="BloomGauge panel">
      <div className="mb-in" ref={inner}>
        <div className="mb-hd">
          <span className="mb-dot" data-tone={header.tone} aria-hidden="true" />
          <div className="mb-who">
            <strong>{header.head}</strong>
            {header.sub && <span>{holdTogether(header.sub)}</span>}
          </div>
          {trial && (
            <>
              <span className="mb-pill">Trial</span>
              {!trial.ending && (
                <button
                  type="button"
                  className="mb-end"
                  disabled={busy || stale}
                  onClick={endTheTrial}
                >
                  End
                </button>
              )}
            </>
          )}
        </div>
        {!ask && error && (
          <p className="mb-alert" role="alert">
            {error}
          </p>
        )}

        {kind === 'starting' && (
          <div className="mb-sec">
            <div className="mb-wait">
              <span className="mb-spin" aria-hidden="true" />
              Opening the local service
            </div>
          </div>
        )}
        {kind === 'setup' && (
          <div className="mb-sec">
            <button
              type="button"
              className="mb-btn primary wide"
              onClick={openApp}
            >
              Open BloomGauge
            </button>
          </div>
        )}

        {(kind === 'ready' || kind === 'stopped') && earnings && (
          <div className="mb-earn">
            <div className="mb-row">
              <div>
                <div className="mb-eyebrow">Today</div>
                <div className="mb-today">{money(earnings.today)}</div>
              </div>
              <div className="mb-side">
                {earnings.rate != null && (
                  <span>
                    Now <b>{nowText(earnings.rate, unit)}</b>
                  </span>
                )}
                {earnings.balance != null && (
                  <span>
                    Balance <b>{money(earnings.balance)}</b>
                  </span>
                )}
              </div>
            </div>
            {bars.length > 0 && (
              <>
                <div
                  className="mb-bars"
                  role="group"
                  aria-label={`Earnings, last ${hours} hours`}
                >
                  {bars.map((b, i) => (
                    <button
                      key={b.at}
                      type="button"
                      className={
                        b.current ? 'cur' : b.usd == null ? 'gap' : undefined
                      }
                      style={{
                        height: `${Math.max(2, Math.round(b.ratio * 36))}px`,
                      }}
                      aria-pressed={picked === i}
                      aria-label={b.caption}
                      onClick={() => setPicked(picked === i ? null : i)}
                    />
                  ))}
                </div>
                <div className="mb-cap">
                  {picked != null && bars[picked]
                    ? bars[picked].caption
                    : `Last ${hours} hours`}
                </div>
              </>
            )}
            {menubarLine(current?.network ?? null) && (
              <div className="mb-cap mb-shared">{menubarLine(current?.network ?? null)}</div>
            )}
          </div>
        )}

        {kind === 'stopped' && (
          <div className="mb-sec">
            <button
              type="button"
              className="mb-btn primary wide"
              disabled={waiting || !manual?.providerControl.canStart}
              aria-pressed={ask?.kind === 'start'}
              onClick={() => choose({ kind: 'start', id: startId ?? '' })}
            >
              Start Darkbloom
            </button>
            {/* Why Start is off, in the Mac's words, so a grey button is never the whole answer. */}
            {!waiting && !manual?.providerControl.canStart && (
              <div className="mb-cap">{startBlocker(manual)}</div>
            )}
            {bar(ask?.kind === 'start')}
          </div>
        )}

        {showControls && (strip || rows.length > 0) && (
          <div className="mb-sec">
            <div className="mb-eyebrow">Model</div>
            {strip && (
              <div className="mb-strip" data-tone={strip.tone}>
                <MiniDots states={strip.states} />
                <div className="mb-strip-text">
                  <b>{holdTogether(strip.text)}</b>
                  <span>{strip.sub}</span>
                </div>
              </div>
            )}
            {rows.length > 0 &&
              !(strip && (live || readout?.value.kind === 'held')) && (
                <div className="mb-list" role="group" aria-label="Models">
                  {rows.map((r) => {
                    const selected =
                      ask?.kind === 'model' ? ask.id === r.id : r.on;
                    return (
                      <button
                        key={r.id}
                        type="button"
                        className="mb-opt"
                        aria-pressed={selected}
                        disabled={waiting || !!r.blocked}
                        onClick={() => choose({ kind: 'model', id: r.id })}
                      >
                        <span className="mb-tick" aria-hidden="true">
                          {selected ? '✓' : ''}
                        </span>
                        <span className="mb-nm">
                          {r.name}
                          {r.blocked && <small>{r.blocked}</small>}
                        </span>
                        {r.home && (
                          <span className="mb-chip">{chipText(applied)}</span>
                        )}
                        {r.estimate && (
                          <span className="mb-pay">{r.estimate}</span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            {bar(ask?.kind === 'model')}
          </div>
        )}

        {showControls && (
          <div className="mb-sec">
            <div className="mb-eyebrow">Mode</div>
            <div className="mb-seg" role="group" aria-label="Mode">
              {MODES.map(({ mode: m, label }) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={applied.mode === m}
                  data-preview={ask?.kind === 'mode' && ask.mode === m}
                  disabled={
                    waiting ||
                    (m === 'autopilot' &&
                      applied.mode !== 'autopilot' &&
                      !applied.canJoin)
                  }
                  onClick={() => choose({ kind: 'mode', mode: m })}
                >
                  {label}
                </button>
              ))}
            </div>
            {bar(ask?.kind === 'mode')}
          </div>
        )}

        {showControls && (
          <div className="mb-sec">
            <div className="mb-eyebrow">Darkbloom</div>
            <div className="mb-two">
              <button
                type="button"
                className="mb-btn"
                disabled={waiting}
                aria-pressed={ask?.kind === 'restart'}
                onClick={() => choose({ kind: 'restart' })}
              >
                Restart
              </button>
              <button
                type="button"
                className="mb-btn"
                disabled={waiting}
                aria-pressed={ask?.kind === 'stop'}
                onClick={() => choose({ kind: 'stop' })}
              >
                Stop
              </button>
            </div>
            {bar(ask?.kind === 'restart' || ask?.kind === 'stop')}
          </div>
        )}

        <div className="mb-ft">
          {kind !== 'setup' && (
            <button type="button" className="mb-open" onClick={openApp}>
              <BloomMark size={16} />
              Open BloomGauge
            </button>
          )}
          <button
            type="button"
            className="mb-more"
            aria-label="More"
            aria-haspopup="menu"
            onClick={() => tell({ type: 'menu' })}
          >
            ⋯
          </button>
        </div>
      </div>
    </div>
  );
}
