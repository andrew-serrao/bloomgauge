'use client';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import {
  autopilotModelsLine,
  autopilotRead,
  DISABLE_CONFIRM,
  JOIN_CONFIRM,
  JOIN_LINE,
  CHOICE_TEXT,
  autopilotCardShown,
  autopilotCompactShown,
  autopilotJoinShown,
  disableRequest,
  joinRequest,
  phaseLine,
  readAutopilot,
  refusalLine,
  type AutopilotRefusal,
  type AutopilotView,
} from '@/lib/autopilot';
import { startChartPolling } from '@/lib/chart-polling';
import { modelLabel } from '@/lib/model-label';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { AutopilotEarnings } from './autopilot-earnings';
import { JoinedLine, JoinProgress } from './autopilot-join';
import { AutopilotQualifyLive } from './autopilot-qualify';
import { useSetupCardOnScreen } from './darkbloom-setup';
import { InfoTip } from './info-tip';
import './autopilot-card.css';
import { countFeature } from '@/lib/feature-counts';
import type { FeatureEvent } from '@/lib/feature-events';

const AUTOPILOT = '/api/autopilot';

/** GET /api/autopilot, every 15 s (every 2 s while the person's Join or Turn off runs) while
 * the screen shows in a visible page. `readHidden` (More › Settings' row): one read when the
 * screen shows in a hidden page and nothing was read yet (autopilotRead). */
export function useAutopilotView(active: boolean, readHidden = false) {
  const visible = usePageVisible();
  const [view, setView] = useState<AutopilotView | null>(null);
  const working = view?.command?.status === 'working';
  const read = autopilotRead({
    active,
    visible,
    known: view !== null,
    readHidden,
  });
  useEffect(() => {
    if (read !== 'once') return;
    const control = new AbortController();
    sharedGet(AUTOPILOT, 2500, control.signal)
      .then((value) => {
        const next = readAutopilot(value);
        if (next) setView(next);
      })
      .catch(() => {}); // the next read (once the page shows) tries again
    return () => control.abort();
  }, [read]);
  useEffect(() => {
    if (read !== 'poll') return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: working ? 2000 : 15000,
      load: (signal) => sharedGet(AUTOPILOT, working ? 1000 : 2500, signal),
      onValue: (value) => {
        const next = readAutopilot(value);
        if (next) setView(next);
      },
      onError: () => {}, // the optimizer controls report a lost connection
    });
  }, [read, working]);
  return [view, setView] as const;
}

async function postAutopilot(body: unknown): Promise<AutopilotView> {
  const response = await fetch(AUTOPILOT, {
    method: 'POST',
    cache: 'no-store',
    signal: AbortSignal.timeout(15000),
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'autopilot',
    },
    body: JSON.stringify(body),
  });
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(
      value &&
        typeof value === 'object' &&
        'error' in value &&
        typeof value.error === 'string'
        ? value.error
        : 'BloomGauge couldn’t send this to Darkbloom. Try again.',
    );
    error.name = response.status >= 500 ? 'ServerError' : 'Refused';
    throw error;
  }
  forgetShared(AUTOPILOT);
  const view = readAutopilot(value);
  if (!view)
    throw new Error('Reply incomplete. Check again shortly.');
  return view;
}

/** Join, as the Join… confirmation sends it: Control › Now's Confirm in the Autopilot preview
 * (beta 59). The same request and receipts; a lost reply is retried with the same ID. */
export function joinAutopilot(requestId: string): Promise<AutopilotView> {
  return postAutopilot(joinRequest(requestId));
}

/** "Cancel" on a join that still waits for a running request (nothing was sent to Darkbloom). */
export function cancelAutopilotJoin(requestId: string): Promise<AutopilotView> {
  return postAutopilot({ action: 'cancel', requestId });
}

/** One fresh read of GET /api/autopilot (Control › Now's "Check again" after a Join Darkbloom
 * hasn't confirmed); null when it can't be read. */
export async function refreshAutopilot(): Promise<AutopilotView | null> {
  forgetShared(AUTOPILOT);
  try {
    return readAutopilot(await sharedGet(AUTOPILOT, 2500));
  } catch {
    return null;
  }
}

/** A button, its confirmation, then the POST. A lost reply keeps the request ID, so trying
 * again asks about the same command (the Mac answers it again; nothing is sent twice). */
function Confirmed({
  trigger,
  confirmText,
  confirmLabel,
  workingLabel,
  cancelLabel,
  danger = false,
  request,
  onView,
  extra,
  prominent = false,
  counted,
}: {
  trigger: string;
  /** "Title? Body…": the first question is the dialog's title. */
  confirmText: string;
  confirmLabel: string;
  workingLabel: string;
  cancelLabel: string;
  danger?: boolean;
  request: (requestId: string) => unknown;
  onView: (view: AutopilotView) => void;
  /** Shown next to the button (the banner's Keep Autopilot), not during the confirmation. */
  extra?: ReactNode;
  /** A solid button (the card's Turn off), not an outline. */
  prominent?: boolean;
  /** Anonymous feature counts: counted once the Mac accepted it. */
  counted?: FeatureEvent;
}) {
  const titleId = useId();
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const pendingId = useRef<string | null>(null);
  const [title, ...rest] = confirmText.split('? ');
  async function send() {
    if (sending) return;
    setSending(true);
    setError('');
    const requestId = pendingId.current ?? crypto.randomUUID();
    pendingId.current = requestId;
    try {
      onView(await postAutopilot(request(requestId)));
      if (counted) countFeature(counted);
      pendingId.current = null;
      setConfirming(false);
    } catch (e) {
      const lost =
        !(e instanceof Error) ||
        ['AbortError', 'TimeoutError', 'TypeError', 'ServerError'].includes(
          e.name,
        );
      if (!lost) pendingId.current = null; // refused: nothing was sent
      setError(
        lost
          ? 'Interrupted. Try again; nothing is sent twice.'
          : (e as Error).message,
      );
    } finally {
      setSending(false);
    }
  }
  return (
    <>
      {confirming ? (
        <div
          className="autopilot-confirm"
          role="dialog"
          aria-labelledby={titleId}
        >
          <p>
            <strong id={titleId}>{title}?</strong> {rest.join('? ')}
          </p>
          <div className="provider-actions">
            {danger ? (
              <button
                type="button"
                className="darkbloom-danger"
                disabled={sending}
                onClick={send}
              >
                {sending ? workingLabel : confirmLabel}
              </button>
            ) : (
              <Button disabled={sending} onClick={send}>
                {sending ? workingLabel : confirmLabel}
              </Button>
            )}
            <Button
              variant="ghost"
              disabled={sending}
              onClick={() => {
                setConfirming(false);
                setError('');
              }}
            >
              {cancelLabel}
            </Button>
          </div>
        </div>
      ) : (
        <div className="provider-actions">
          <Button
            variant={prominent ? 'default' : 'outline'}
            onClick={() => setConfirming(true)}
          >
            {trigger}
          </Button>
          {extra}
        </div>
      )}
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

/** "Turn off Autopilot…" (the Mac and, since 1.60, the owner’s phone). */
export function TurnOff({
  view,
  onView,
  extra,
  prominent = false,
}: {
  view: AutopilotView;
  onView: (view: AutopilotView) => void;
  extra?: ReactNode;
  prominent?: boolean;
}) {
  if (!view.canDisable)
    return (
      <>
        {view.disableNote && <p className="small muted">{view.disableNote}</p>}
        {extra && <div className="provider-actions">{extra}</div>}
      </>
    );
  return (
    <Confirmed
      trigger="Turn off Autopilot…"
      confirmText={DISABLE_CONFIRM}
      confirmLabel="Turn off Autopilot"
      workingLabel="Turning off…"
      cancelLabel="Keep Autopilot"
      danger
      request={disableRequest}
      onView={onView}
      extra={extra}
      prominent={prominent}
      counted="action.autopilot_off"
    />
  );
}

/** "Join…" in More › Settings (Mac, 0.9.16+), or why not yet (0.9.15, older versions). */
function Join({
  view,
  onView,
}: {
  view: AutopilotView;
  onView: (view: AutopilotView) => void;
}) {
  if (view.joinNote) return <p className="small">{view.joinNote}</p>;
  if (!view.canJoin) return null;
  return (
    <Confirmed
      trigger="Join…"
      confirmText={JOIN_CONFIRM}
      confirmLabel="Join Autopilot"
      workingLabel="Joining…"
      cancelLabel="Not now"
      request={joinRequest}
      onView={onView}
      counted="action.autopilot_on"
    />
  );
}

/** The person's own Join or Turn off while it runs, then its result. */
function CommandResult({ view }: { view: AutopilotView }) {
  const command = view.command;
  if (!command) return null;
  // Join has its own words and motion (autopilot-join.tsx): the three-step bar while Darkbloom
  // works, then the drawn check. Turn off keeps its one line.
  if (command.action === 'enable' && command.status === 'working')
    return <JoinProgress command={command} at={view.at} />;
  if (command.action === 'enable' && command.status === 'done')
    return <JoinedLine command={command} />;
  return (
    <div
      className={`autopilot-result ${command.status}`}
      role="status"
      aria-live="polite"
    >
      <p>{command.detail}</p>
    </div>
  );
}

const PILL: Record<string, string> = {
  shadow: 'Trial · watching only',
  waiting: 'Enrolled · waiting',
  active: 'Active',
  transitioning: 'Changing models',
  recovering: 'Finishing a change',
  paused: 'Paused',
  off: 'Off',
};

/** Darkbloom Autopilot on this Mac. The Earnings pulse (`compact`): for an enrolled Mac or
 * the result of the person's own Turn off. Control › Now: only that Turn off's result, since an
 * enrolled Mac's Control tab is AutopilotModelsNotice (OptimizerTab returns before Now; 1.62
 * polish 18 deleted the enrolled card body that never showed). Never for a Mac that hasn't
 * joined (Andrew, Oct 7): Join is AutopilotSetting's row in More › Settings. Never during a new
 * install's setup (autopilotCardShown). */
export function AutopilotCard({ compact = false }: { compact?: boolean }) {
  const active = useScreenActive();
  const setupCard = useSetupCardOnScreen();
  const navigation = useAppNavigation();
  const titleId = useId();
  const [view] = useAutopilotView(active);
  if (!view) return null;
  if (compact) {
    if (!autopilotCompactShown(view, setupCard)) return null;
    return (
      <div className="autopilot-card compact" role="status">
        <div className="autopilot-head">
          <strong>Darkbloom Autopilot</strong>
          <small>{view.enrolled ? PILL[view.phase ?? ''] : PILL.off}</small>
        </div>
        <p>
          {view.enrolled
            ? phaseLine(view, modelLabel)
            : (view.command?.detail ?? '')}
        </p>
        <button
          type="button"
          className="text-link"
          onClick={() => navigation.navigate('now')}
        >
          Autopilot details ›
        </button>
      </div>
    );
  }
  // Just turned off here: only that result, no Join offer and no link (it is on this screen).
  if (!autopilotCardShown(view, setupCard) || view.enrolled) return null;
  return (
    <section className="autopilot-card off" aria-labelledby={titleId}>
      <div className="autopilot-head">
        <strong id={titleId}>Darkbloom Autopilot</strong>
        <small>{PILL.off}</small>
      </div>
      <CommandResult view={view} />
    </section>
  );
}

/** More › Settings' "Darkbloom Autopilot" row (#autopilot; Andrew, Oct 7): the one quiet place
 * to join, on the Mac. One line, Join… with the same confirmation as before, then the
 * result of that Join (with the way to the card on Models once enrolled). Nothing on the phone,
 * during setup, or for an enrolled Mac that didn't just join here (autopilotJoinShown). */
export function AutopilotSetting({
  anchor = 'autopilot',
  joinButton = true,
}: {
  anchor?: string;
  /** false on Control › Now (beta 59): its Confirm bar joins (joinAutopilot), not a Join… here. */
  joinButton?: boolean;
}) {
  const active = useScreenActive();
  const setupCard = useSetupCardOnScreen();
  const navigation = useAppNavigation();
  // Read even when the page is hidden: this row is the only way to join (Oct 7).
  const [view, setView] = useAutopilotView(active, true);
  if (!autopilotJoinShown(view, setupCard)) return null;
  const joined = view!.enrolled;
  return (
    <div id={anchor} className="settings-row autopilot-setting">
      <div>
        <strong>
          Darkbloom Autopilot ·{' '}
          {joined ? (PILL[view!.phase ?? ''] ?? 'Joined') : 'Not joined'}
          <InfoTip label="Autopilot or the Manager">{CHOICE_TEXT}</InfoTip>
        </strong>
        {!joined && <p className="footnote">{JOIN_LINE}</p>}
      </div>
      {joined ? (
        <button
          type="button"
          className="text-link"
          onClick={() => navigation.navigate('now')}
        >
          Autopilot details ›
        </button>
      ) : joinButton ? (
        <Join view={view!} onView={setView} />
      ) : (
        view!.joinNote && <p className="small">{view!.joinNote}</p>
      )}
      {/* Only Join's own result here; a Turn off's shows on Control › Now. */}
      {view!.command?.action === 'enable' && <CommandResult view={view!} />}
    </div>
  );
}

/** The whole Models tab while this Mac is enrolled in Darkbloom Autopilot (TRIM-UI): the one
 * notice and the existing Turn off flow; the tab adds the read-only Model demand under it.
 * Beta 58 (Andrew's Autopilot pivot): Darkbloom's floor and today's floor conditions too, the
 * only place an enrolled Mac sees them (AutopilotCard on Now shows only a Turn off's result). */
export function AutopilotModelsNotice({
  view,
  onView,
}: {
  view: AutopilotView;
  onView: (view: AutopilotView) => void;
}) {
  const titleId = useId();
  return (
    <section
      className={`autopilot-card autopilot-models-notice ${view.phase ?? 'unknown'}`}
      aria-labelledby={titleId}
    >
      <div className="autopilot-head">
        <strong id={titleId}>Darkbloom Autopilot</strong>
        <small>{PILL[view.phase ?? ''] ?? ''}</small>
      </div>
      {/* A Join's bar or check leads (the moment the person is waiting for); a Turn off's line
          stays under its button. */}
      {view.command?.action === 'enable' && <CommandResult view={view} />}
      <p>{autopilotModelsLine(view)}</p>
      <AutopilotEarnings />
      <AutopilotQualifyLive />
      <div className="autopilot-turn-off">
        <TurnOff view={view} onView={onView} prominent />
      </div>
      {view.command?.action !== 'enable' && <CommandResult view={view} />}
    </section>
  );
}

/** The banner Model controls and the Manager card show when a pick, Start or On was refused
 * because of Autopilot (S1a's codes; nothing was sent): the reason and the choice to turn
 * Autopilot off (with its confirmation) or keep it. */
export function AutopilotRefusalNotice({
  refusal,
  onClose,
}: {
  refusal: AutopilotRefusal;
  onClose: () => void;
}) {
  const active = useScreenActive();
  const [view, setView] = useAutopilotView(active);
  const offer =
    refusal.code === 'autopilot' && refusal.choices.includes('disable');
  const close = (
    <Button variant="ghost" onClick={onClose}>
      {refusal.code === 'autopilot' ? 'Keep Autopilot' : 'OK'}
    </Button>
  );
  return (
    <div className="notice autopilot-refusal" role="status">
      <p>{refusalLine(refusal)}</p>
      {view?.command && <CommandResult view={view} />}
      {offer && view?.enrolled ? (
        <TurnOff view={view} onView={setView} extra={close} />
      ) : (
        <div className="provider-actions">{close}</div>
      )}
    </div>
  );
}
