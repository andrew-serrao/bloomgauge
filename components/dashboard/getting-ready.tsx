'use client';
import { useCallback, useEffect, useLayoutEffect, useState } from 'react';
import { Check, ExternalLink, Loader2, RefreshCw, X } from 'lucide-react';
import {
  INSTALL_FAILED,
  cardFor,
  codeExpiry,
  newCodeRequest,
  onScreenFor,
  readSetupState,
  readyHeading,
  readyProgress,
  readyRows,
  retryRequest,
  type ReadyRow,
  type SetupState,
} from '@/lib/getting-ready';
import { postSetup } from '@/lib/darkbloom-consent';
import {
  SETUP_CARD_PENDING,
  setupCardScreen,
  type DarkbloomSetupView,
} from '@/lib/darkbloom-setup';
import { openSupportReport } from '@/lib/support-issues';
import { forgetShared } from '@/lib/shared-get';
import { DarkbloomSetupCard, useSetupStepsAnswer } from './darkbloom-setup';
import { OverviewConsentCard } from './darkbloom-consent';

/** GET /api/darkbloom-setup while `active` (Overview on the Mac): every 2 s while this Mac
 * isn't serving yet or a setup runs, else once a minute (reading the state has Darkbloom list
 * its models every 30 s at most; an earning Mac needs none of it). null until read, and on
 * the phone, which gets 404 (setup is Mac-only). */
export function useSetupState(active: boolean, settingUp = true) {
  const [state, setState] = useState<SetupState | null>(null),
    [missing, setMissing] = useState(false),
    [version, setVersion] = useState(0);
  const fast =
    settingUp ||
    (!!state &&
      ['working', 'failed', 'paused', 'removing'].includes(state.phase));
  useEffect(() => {
    if (!active || missing) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      let again = true;
      try {
        const response = await fetch('/api/darkbloom-setup', {
          cache: 'no-store',
          signal: control.signal,
        });
        if (response.status === 404 || response.status === 403) {
          setMissing(true);
          again = false;
          return;
        }
        if (response.ok) {
          const value = readSetupState(await response.json());
          if (value) setState(value);
        }
      } catch {
        /* Tried again below. */
      } finally {
        if (again && !control.signal.aborted)
          timer = setTimeout(read, fast ? 2000 : 60000);
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, missing, version, fast]);
  const refresh = useCallback(() => {
    forgetShared('/api/darkbloom-setup');
    setVersion((n) => n + 1);
  }, []);
  return { state, missing, refresh };
}

/** Overview's Darkbloom card: Getting ready while BloomGauge sets Darkbloom up, the consent
 * for a Mac it can set up, else the checklist (a Darkbloom it leaves alone, the phone). */
export function DarkbloomSetupArea({
  setup,
  memoryGB,
  active,
}: {
  setup: DarkbloomSetupView | null;
  memoryGB?: number | null;
  active: boolean;
}) {
  const { state, missing, refresh } = useSetupState(active, !!setup?.show);
  const [checklistShown, setChecklistShown] = useState(false);
  const kind = missing
    ? setup?.show
      ? 'checklist'
      : 'none'
    : cardFor(state, !!setup?.show);
  // The first read, or the signature check of an installed Darkbloom (seconds): no card
  // yet, rather than one card and then another.
  const pending = !missing && (!state || state.phase === 'checking');
  // What's on screen, for the Earnings notice and "See the setup steps" on every screen.
  const onScreen = onScreenFor(kind, pending, checklistShown, !!setup);
  const { card, openable } = onScreen;
  useLayoutEffect(() => {
    setupCardScreen.set({ card, openable, pending });
  }, [card, openable, pending]);
  useEffect(() => () => setupCardScreen.set(SETUP_CARD_PENDING), []);
  if (pending) return null;
  switch (kind) {
    case 'getting-ready':
      return <GettingReadyCard state={state!} onChanged={refresh} />;
    case 'consent':
      return <OverviewConsentCard onAgreed={refresh} />;
    case 'removing':
      return (
        <section className="panel darkbloom-setup" aria-live="polite">
          <h2 className="darkbloom-ready-title">Removing Darkbloom…</h2>
          <p className="darkbloom-setup-intro">
            BloomGauge is stopping Darkbloom and moving it to the Trash.
          </p>
        </section>
      );
    case 'checklist':
      return (
        <DarkbloomSetupCard
          setup={setup}
          memoryGB={memoryGB}
          note={state?.phase === 'leave-alone' ? state.leaveAlone : null}
          inApp={!missing}
          onShown={setChecklistShown}
        />
      );
    default:
      // Still reachable from "See the setup steps".
      return (
        <DarkbloomSetupCard
          setup={setup}
          memoryGB={memoryGB}
          inApp={!missing}
          onShown={setChecklistShown}
        />
      );
  }
}

function StepMark({ row, index }: { row: ReadyRow; index: number }) {
  const done = row.status === 'done' || row.status === 'skipped';
  return (
    <span className="darkbloom-step-mark" aria-hidden>
      {done ? (
        <Check size={15} />
      ) : row.status === 'failed' ? (
        <X size={15} />
      ) : row.status === 'active' || row.status === 'waiting' ? (
        <Loader2 size={15} className="darkbloom-spin" />
      ) : (
        index + 1
      )}
    </span>
  );
}

/** Overview: in-app setup's live steps. Nothing to press unless something needs the person. */
export function GettingReadyCard({
  state,
  onChanged,
  now: nowOverride,
}: {
  state: SetupState;
  onChanged: () => void;
  now?: number;
}) {
  const [clock, setClock] = useState(() => Date.now() / 1000);
  const [busy, setBusy] = useState(''),
    [error, setError] = useState('');
  // "See the setup steps" lands here while this card is on screen.
  const answerRef = useSetupStepsAnswer();
  useEffect(() => {
    const timer = setInterval(() => setClock(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, []);
  const now = nowOverride ?? clock;
  const rows = readyRows(state, now);
  const heading = readyHeading(state);
  const failure = state.phase === 'failed' ? state.failure : null;
  async function send(kind: 'retry' | 'new-code') {
    setBusy(kind);
    setError('');
    try {
      const id = crypto.randomUUID();
      await postSetup(
        '/api/darkbloom-setup',
        kind === 'retry' ? retryRequest(id) : newCodeRequest(id),
      );
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Try again in a moment.');
    } finally {
      setBusy('');
    }
  }
  return (
    <section
      ref={answerRef}
      className={`panel darkbloom-setup darkbloom-ready ${failure ? 'failed' : ''}`}
      aria-labelledby="darkbloom-ready-title"
    >
      <div className="darkbloom-setup-heading">
        <div>
          <h2 id="darkbloom-ready-title">{heading.title}</h2>
        </div>
        <span className="darkbloom-setup-progress">{readyProgress(rows)}</span>
      </div>
      <p className="darkbloom-setup-intro" role={failure ? 'alert' : undefined}>
        {heading.line}
      </p>
      {failure?.fallback && (
        // Try again and Send report sit right below (the failed state's actions).
        <div className="darkbloom-fallback">
          <p>{failure.fallbackText || INSTALL_FAILED}</p>
        </div>
      )}
      {(state.phase === 'failed' || state.phase === 'paused') && (
        <div className="darkbloom-ready-actions">
          {state.can.retry && (
            <button
              type="button"
              className="setup-primary"
              disabled={!!busy}
              onClick={() => void send('retry')}
            >
              <RefreshCw size={15} />
              {busy === 'retry'
                ? 'Starting…'
                : state.phase === 'paused'
                  ? 'Continue setup'
                  : 'Try again'}
            </button>
          )}
          {state.phase === 'failed' && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => openSupportReport('setup', 'setup')}
            >
              Send report
            </button>
          )}
        </div>
      )}
      <ol className="darkbloom-steps">
        {rows.map((row, i) => (
          <li
            key={row.id}
            className={
              row.status === 'done' || row.status === 'skipped'
                ? 'done'
                : row.status === 'failed'
                  ? 'failed'
                  : row.status === 'active' || row.status === 'waiting'
                    ? 'active'
                    : undefined
            }
          >
            <StepMark row={row} index={i} />
            <div>
              <strong>
                {row.title}
                {row.time && (
                  <span className="darkbloom-step-time"> · {row.time}</span>
                )}
              </strong>
              <p>{row.detail}</p>
              {row.progress != null && (
                <div className="darkbloom-progress">
                  <div
                    className="darkbloom-progress-bar"
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(row.progress * 100)}
                  >
                    <span
                      style={{ width: `${Math.round(row.progress * 100)}%` }}
                    />
                  </div>
                  <small>
                    {Math.round(row.progress * 100)}%
                    {row.amount ? ` · ${row.amount}` : ''}
                  </small>
                  {row.id === 'download' && (
                    <small className="darkbloom-progress-note">
                      You can close this window: the download keeps going.
                    </small>
                  )}
                </div>
              )}
              {row.code && (
                <div className="darkbloom-code">
                  <div>
                    <span>Code</span>
                    <code
                      aria-label={`Sign-in code ${row.code.split('').join(' ')}`}
                    >
                      {row.code}
                    </code>
                  </div>
                  {row.url && (
                    <a
                      className="secondary-button"
                      href={row.url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open again <ExternalLink size={14} />
                    </a>
                  )}
                  <small>
                    BloomGauge never sees your password.{' '}
                    {codeExpiry(row.expiresAt, now) ?? ''}
                  </small>
                </div>
              )}
              {row.newCode && (
                <button
                  type="button"
                  className="secondary-button darkbloom-new-code"
                  disabled={!!busy}
                  onClick={() => void send('new-code')}
                >
                  {busy === 'new-code'
                    ? 'Getting a new code…'
                    : 'Get a new code'}
                </button>
              )}
            </div>
          </li>
        ))}
      </ol>
      {error && (
        <p className="notice darkbloom-setup-memory" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
