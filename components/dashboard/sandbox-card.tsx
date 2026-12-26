'use client';
// More › This Mac › Sandbox: the Darkbloom Sandbox add-on's state, job slots, pay and disk, with
// Pause, Resume, jobs at a time and Repair (native/sandbox_control.py; words in lib/sandbox.ts).
// Every command asks first; the phone may only pause and resume. No card without the add-on.
import { useEffect, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import {
  AUTO_LABEL,
  AUTO_LINE,
  CACHE_LABEL,
  INFERENCE_HELD_TEXT,
  INTERRUPTED,
  LINUX_MAX,
  MACOS_MAX,
  PAUSE_CONFIRM,
  PHONE_TEXT,
  REPAIR_CONFIRM,
  SANDBOX_ACTION,
  SANDBOX_INFO,
  SANDBOX_PATH,
  SANDBOX_TITLE,
  SLOTS_CONFIRM,
  UNCONFIRMED,
  autoRequest,
  cacheMeter,
  imageLines,
  pauseRequest,
  payRows,
  readSandbox,
  readingText,
  repairRequest,
  repairShown,
  resumeRequest,
  sandboxBusy,
  sandboxControls,
  showSandbox,
  slotLines,
  slotsBlocker,
  slotsRequest,
  stateText,
  stateWarn,
  weekPayText,
  type SandboxRequest,
  type SandboxView,
} from '@/lib/sandbox';
import { usePageVisible } from '@/lib/use-page-visibility';
import { InfoTip } from './info-tip';
import { ActionRow, FoldRow, StdRows, SwitchRow } from './std-rows';
import './sandbox-card.css';

/** Which confirmation is open. */
export type Asking = 'pause' | 'resume' | 'repair' | 'slots' | null;

export type SandboxUi = {
  asking: Asking;
  sending: boolean;
  error: string;
  /** The jobs-at-a-time choice; null until the person picks (the current counts). */
  linux: number | null;
  macos: number | null;
  slotsOpen: boolean;
};
export type SandboxActions = {
  ask: (what: Asking) => void;
  confirm: () => void;
  choose: (linux: number | null, macos: number | null) => void;
  auto: (on: boolean) => void;
  openSlots: (open: boolean) => void;
};

const CONFIRM_TEXT = {
  pause: PAUSE_CONFIRM,
  resume: 'The Sandbox takes jobs again.',
  repair: REPAIR_CONFIRM,
  slots: SLOTS_CONFIRM,
} as const;
const CONFIRM_TITLE = {
  pause: 'Pause the Sandbox?',
  resume: 'Resume the Sandbox?',
  repair: 'Repair the Sandbox?',
  slots: 'Change jobs at a time?',
} as const;
/** The box opens below the rows, so a short window would hide it. Stable, so a poll never scrolls. */
const showConfirm = (box: HTMLElement | null) => {
  box?.scrollIntoView({ block: 'nearest' });
};
const CONFIRM_BUTTON = {
  pause: 'Pause',
  resume: 'Resume',
  repair: 'Repair',
  slots: 'Change',
} as const;

/** The card for one reading and one screen state (the component below keeps them; tests render
 * this directly). */
export function SandboxCardView({
  view,
  ui,
  on,
  now,
}: {
  view: SandboxView;
  ui: SandboxUi;
  on: SandboxActions;
  now?: number;
}) {
  const busy = sandboxBusy(view);
  const locked = ui.sending || busy;
  const reading = readingText(view, now);
  const slots = slotLines(view);
  const images = imageLines(view);
  const meter = cacheMeter(view);
  const week = weekPayText(view);
  const rows = payRows(view);
  const counts = view.totals;
  const linux = ui.linux ?? counts?.linux ?? 0;
  const macos = ui.macos ?? counts?.macos ?? 0;
  const blocked = counts ? slotsBlocker(view, linux, macos) : '';
  const result = view.result;
  const readable = sandboxControls(view);
  const showAutoSwitch = view.canAuto && readable;
  const showRepair = readable && repairShown(view);
  const asking = ui.asking;
  return (
    <section className="panel std-card sandbox-card" aria-label={SANDBOX_TITLE}>
      <div className="panel-heading">
        <h2 className="std-card-title">
          {SANDBOX_TITLE}
          <InfoTip label="About the Sandbox">{SANDBOX_INFO}</InfoTip>
        </h2>
        <small
          className="std-state"
          data-tone={stateWarn(view) ? 'warn' : undefined}
        >
          {stateText(view)}
        </small>
      </div>
      {reading && <p className="small muted">{reading}</p>}
      {view.blocker && !busy && (
        <output className="footnote manual-blocker">{view.blocker}</output>
      )}
      {view.stuck && (
        <output className="footnote manual-blocker">
          A slot looks stuck: more slots are taken than jobs are running.
        </output>
      )}
      <StdRows label="Sandbox status">
        {slots.map((line) => (
          <div className="std-row" key={line}>
            <span className="std-row-text">
              <strong>{line}</strong>
            </span>
          </div>
        ))}
        {images.map((line) => (
          <div className="std-row" key={line}>
            <span className="std-row-text">
              <strong>{line}</strong>
            </span>
          </div>
        ))}
        {view.inferenceHeld === true && (
          <div className="std-row">
            <span className="std-row-text">
              <strong>{INFERENCE_HELD_TEXT}</strong>
            </span>
          </div>
        )}
      </StdRows>
      {meter && (
        <div className="meter" data-key="cache">
          <div>
            <span>{CACHE_LABEL}</span>
            <strong>{meter.text}</strong>
          </div>
          <div className="meter-track">
            <i
              style={{
                width: `${Math.max(meter.share * 100, 1)}%`,
                background: 'var(--c-87b9ff)',
              }}
            />
          </div>
        </div>
      )}
      <StdRows foot>
        {week && (
          <FoldRow label="Recent Sandbox pay" line={week}>
            <ul className="sandbox-pay">
              {rows.map((r) => (
                <li key={r.key}>
                  <span>
                    {r.when}
                    {r.where ? ` · ${r.where}` : ''}
                  </span>
                  <strong>{r.amount}</strong>
                </li>
              ))}
            </ul>
          </FoldRow>
        )}
        {!readable ? null : view.state === 'paused' ? (
          <ActionRow
            label="Resume"
            line="The Sandbox takes jobs again."
            action="Resume"
            actionLabel="Resume the Sandbox"
            disabled={!view.canResume || locked}
            onAction={() => on.ask('resume')}
          />
        ) : (
          <ActionRow
            label="Pause"
            line="Running jobs finish. No new jobs start."
            action="Pause"
            actionLabel="Pause the Sandbox"
            disabled={!view.canPause || locked}
            onAction={() => on.ask('pause')}
          />
        )}
        {showRepair && !view.remote && (
          <ActionRow
            label="Repair Sandbox"
            line="Runs Darkbloom’s installer again."
            action="Repair"
            actionLabel="Repair the Sandbox"
            disabled={!view.canRepair || locked}
            onAction={() => on.ask('repair')}
          >
            {!view.canRepair && !locked && view.repairBlocker && (
              <p className="small muted">{view.repairBlocker}</p>
            )}
          </ActionRow>
        )}
        {view.remote ? (
          <div className="std-row">
            <span className="std-row-text">
              <strong>{PHONE_TEXT}</strong>
              <small>Jobs at a time, Repair and the repair switch.</small>
            </span>
          </div>
        ) : (
          readable && (
            <FoldRow
              label="Jobs at a time"
              line={
                counts
                  ? `Linux ${counts.linux}, macOS ${counts.macos}`
                  : 'Not known'
              }
              open={ui.slotsOpen || asking === 'slots'}
              onToggle={on.openSlots}
            >
              <fieldset
                className="manual-trial-hours sandbox-slots"
                disabled={locked || !view.canSlots}
              >
                <legend>Linux</legend>
                <label className="tune-input">
                  <select
                    aria-label="Linux jobs at a time"
                    value={linux}
                    onChange={(e) => {
                      on.choose(Number(e.target.value), macos);
                      on.ask(null);
                    }}
                  >
                    {Array.from({ length: LINUX_MAX + 1 }, (_, n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                </label>
              </fieldset>
              <fieldset
                className="manual-trial-hours model-slots-choices"
                disabled={locked || !view.canSlots}
              >
                <legend>macOS</legend>
                {Array.from({ length: MACOS_MAX + 1 }, (_, n) => (
                  <button
                    key={n}
                    type="button"
                    aria-pressed={macos === n}
                    className={macos === n ? 'selected' : undefined}
                    onClick={() => {
                      on.choose(linux, n);
                      on.ask(null);
                    }}
                  >
                    {n}
                  </button>
                ))}
              </fieldset>
              {blocked && counts && view.canSlots && (
                <p className="small muted">{blocked}</p>
              )}
              {!view.canSlots && view.blocker === null && counts && (
                <p className="small muted">
                  Jobs at a time can change when no job is running and the
                  Sandbox is ready or paused.
                </p>
              )}
              {asking !== 'slots' && (
                <div className="provider-actions">
                  <Button
                    variant="outline"
                    disabled={locked || !view.canSlots || !!blocked}
                    onClick={() => on.ask('slots')}
                  >
                    Change
                  </Button>
                </div>
              )}
            </FoldRow>
          )
        )}
        {showAutoSwitch && (
          <SwitchRow
            label={AUTO_LABEL}
            line={AUTO_LINE}
            checked={view.autoRepair}
            disabled={locked}
            onChange={on.auto}
          />
        )}
      </StdRows>
      {asking && (
        <div
          key={asking}
          ref={showConfirm}
          className="notice provider-confirm"
          role="group"
          aria-label={`Confirm: ${CONFIRM_TITLE[asking]}`}
        >
          <strong>{CONFIRM_TITLE[asking]}</strong>
          <p>
            {asking === 'slots'
              ? `Linux ${linux}, macOS ${macos}. ${CONFIRM_TEXT.slots}`
              : CONFIRM_TEXT[asking]}
          </p>
          <div className="provider-actions">
            <Button variant="outline" disabled={locked} onClick={on.confirm}>
              {ui.sending && <LoaderCircle className="spin" />}
              {CONFIRM_BUTTON[asking]}
            </Button>
            <Button
              variant="ghost"
              disabled={ui.sending}
              onClick={() => on.ask(null)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {result && (
        <output className="notice" aria-live="polite">
          {busy && (
            <LoaderCircle size={16} className="spin" aria-hidden="true" />
          )}{' '}
          {result.detail}
        </output>
      )}
      {ui.error && (
        <p className="notice" role="alert">
          {ui.error}
        </p>
      )}
    </section>
  );
}

/** The Sandbox card on More › This Mac. */
export function SandboxCard({ active }: { active: boolean }) {
  const visible = usePageVisible();
  const [view, setView] = useState<SandboxView | null>(null);
  const [ui, setUi] = useState<SandboxUi>({
    asking: null,
    sending: false,
    error: '',
    linux: null,
    macos: null,
    slotsOpen: false,
  });
  const busy = sandboxBusy(view);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'hardware',
      intervalMs: busy ? 2000 : 15000,
      load: async (signal) => {
        const response = await fetch(SANDBOX_PATH, {
          cache: 'no-store',
          signal,
        });
        if (!response.ok) throw new Error(UNCONFIRMED);
        return readSandbox(await response.json());
      },
      onValue: (value) => {
        if (value) setView(value);
      },
      onError: () => {}, // a lost connection keeps the last reading; the next poll tries again
      repeat: true,
    });
  }, [active, visible, busy]);

  async function send(request: SandboxRequest) {
    setUi((u) => ({ ...u, sending: true, error: '' }));
    let error = '';
    try {
      const response = await fetch(SANDBOX_PATH, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': SANDBOX_ACTION,
        },
        body: JSON.stringify(request),
      });
      const value: unknown = await response.json().catch(() => null);
      if (!response.ok)
        throw new Error(
          value &&
            typeof value === 'object' &&
            'error' in value &&
            typeof value.error === 'string'
            ? value.error
            : UNCONFIRMED,
        );
      const next = readSandbox(value);
      if (next) setView(next);
    } catch (e) {
      error =
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : INTERRUPTED;
    } finally {
      setUi((u) => ({ ...u, sending: false, asking: null, error }));
    }
  }

  if (!showSandbox(view)) return null;
  const on: SandboxActions = {
    ask: (asking) => setUi((u) => ({ ...u, asking, error: '' })),
    choose: (linux, macos) => setUi((u) => ({ ...u, linux, macos })),
    openSlots: (slotsOpen) => setUi((u) => ({ ...u, slotsOpen })),
    auto: (value) => void send(autoRequest(value, crypto.randomUUID())),
    confirm: () => {
      const id = crypto.randomUUID();
      if (ui.asking === 'pause') void send(pauseRequest(id));
      else if (ui.asking === 'resume') void send(resumeRequest(id));
      else if (ui.asking === 'repair') void send(repairRequest(id));
      else if (ui.asking === 'slots') {
        const request = slotsRequest(
          view,
          ui.linux ?? view.totals?.linux ?? 0,
          ui.macos ?? view.totals?.macos ?? 0,
          id,
        );
        if (request) void send(request);
      }
    },
  };
  return <SandboxCardView view={view} ui={ui} on={on} />;
}
