'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ExternalLink, LogIn } from 'lucide-react';
import {
  cancelRequest,
  loginNotice,
  loginProblem,
  postSignIn,
  readSignInView,
  SIGNIN_LABEL,
  SIGNIN_PATH,
  signInActions,
  signInExpiry,
  signInLine,
  startRequest,
  type SignInView,
} from '@/lib/darkbloom-signin';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { SetupStepsLink } from './darkbloom-setup';

/** GET /api/darkbloom-setup/signin while `active`, every 3 s (2 s while a sign-in runs).
 * 'phone' on the phone listener, which gets 404 (setup is Mac-only); null until read. */
function useSignInView(active: boolean) {
  const [view, setView] = useState<SignInView | 'phone' | null>(null);
  const [version, setVersion] = useState(0);
  // The run this view follows: one pressed here, or one seen under way (pressed before a
  // reload, or in another window). It stays on screen until it's closed.
  const [followed, follow] = useState<string | null>(null);
  const running = view !== 'phone' && !!view?.running;
  useEffect(() => {
    if (!active || view === 'phone') return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      let again = true;
      try {
        const response = await fetch(SIGNIN_PATH, {
          cache: 'no-store',
          signal: control.signal,
        });
        if (response.status === 404 || response.status === 403) {
          setView('phone');
          again = false;
          return;
        }
        if (response.ok) {
          const value = readSignInView(await response.json());
          if (value) setView(value);
          if (value?.running && value.run) follow(value.run.id);
        }
      } catch {
        /* Tried again below. */
      } finally {
        if (again && !control.signal.aborted)
          timer = setTimeout(read, running ? 2000 : 3000);
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, version, running, view === 'phone']); // eslint-disable-line react-hooks/exhaustive-deps
  const refresh = useCallback(() => setVersion((n) => n + 1), []);
  return { view, setView, refresh, followed, follow };
}

/** The Earnings notice for a missing or expired Darkbloom login, with "Sign in to Darkbloom" on
 * the Mac, and the sign-in itself once pressed: the code to check in the browser, then
 * Darkbloom restarting with the new login. `source`: 'notice' (Earnings: driven by `error`, the
 * earnings error the notice shows) or 'why' (Why not earning?: the Mac's own reading decides,
 * and only the button shows). Renders nothing with no login problem and no sign-in to show. */
export function DarkbloomSignIn({
  source = 'notice',
  error = null,
  confirmed = false,
  className = 'notice darkbloom-signin',
}: {
  source?: 'notice' | 'why';
  error?: string | null;
  /** Earnings were confirmed before: "Last confirmed values remain visible." */
  confirmed?: boolean;
  className?: string;
}) {
  const pageVisible = usePageVisible();
  const screenActive = useScreenActive();
  const fromError = source === 'notice' ? loginProblem(error) : null;
  const [busy, setBusy] = useState(false),
    [refusal, setRefusal] = useState('');
  const [clock, setClock] = useState(() => Date.now() / 1000);
  const [shown, setShown] = useState<string | null>(null);
  const { view, setView, refresh, followed, follow } = useSignInView(
    pageVisible && screenActive && (source === 'why' || !!fromError || !!shown),
  );
  const shownRun = followed ?? shown;
  const setShownRun = (id: string | null) => {
    follow(id);
    setShown(id);
  };
  const mac = view && view !== 'phone' ? view : null;
  const run = mac?.run ?? null;
  const open = !!run && (mac!.running || run.id === shownRun);
  const ticking = open && run!.status === 'working' && !!run!.expiresAt;
  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => setClock(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [ticking]);
  const send = useRef(false);
  async function press(kind: 'start' | 'cancel') {
    if (send.current) return;
    send.current = true;
    setBusy(true);
    setRefusal('');
    try {
      const id = crypto.randomUUID();
      const next = await postSignIn(
        kind === 'start' ? startRequest(id) : cancelRequest(id),
      );
      if (next) {
        setView(next);
        if (kind === 'start' && next.run) setShownRun(next.run.id);
      }
      refresh();
    } catch (e) {
      setRefusal(e instanceof Error ? e.message : 'Try again in a moment.');
    } finally {
      send.current = false;
      setBusy(false);
    }
  }
  const problem = source === 'why' ? (mac?.login ?? null) : fromError;
  if (open && run) {
    const actions = signInActions(run, !!mac?.offer);
    const expiry = signInExpiry(run.expiresAt, clock);
    const expired =
      run.status === 'working' &&
      run.expiresAt != null &&
      run.expiresAt < clock;
    return (
      <section
        className={className}
        aria-live="polite"
        aria-label={SIGNIN_LABEL}
        data-status={run.status}
      >
        <strong className="darkbloom-signin-title">{SIGNIN_LABEL}</strong>
        <p className="darkbloom-signin-line">
          {expired
            ? 'The code expired. Get a new code to try again.'
            : signInLine(run)}
        </p>
        {run.status === 'working' && run.code && !expired && (
          <div className="darkbloom-code">
            <div>
              <span>Code</span>
              <code aria-label={`Sign-in code ${run.code.split('').join(' ')}`}>
                {run.code}
              </code>
            </div>
            {run.url && (
              <a
                className="darkbloom-signin-button"
                href={run.url}
                target="_blank"
                rel="noreferrer"
              >
                Open again <ExternalLink size={14} />
              </a>
            )}
            <small>BloomGauge never sees your password. {expiry ?? ''}</small>
          </div>
        )}
        <div className="darkbloom-signin-actions">
          {actions.again && (
            <button
              type="button"
              className="darkbloom-signin-button primary"
              disabled={busy}
              onClick={() => void press('start')}
            >
              {busy ? 'Starting…' : actions.again}
            </button>
          )}
          {(actions.cancel || expired) && (
            <button
              type="button"
              className="darkbloom-signin-button"
              disabled={busy}
              onClick={() => void press('cancel')}
            >
              Cancel
            </button>
          )}
          {actions.close && (
            <button
              type="button"
              className="darkbloom-signin-button"
              onClick={() => setShownRun(null)}
            >
              Close
            </button>
          )}
        </div>
        {refusal && (
          <p className="darkbloom-signin-refusal" role="alert">
            {refusal}
          </p>
        )}
      </section>
    );
  }
  if (!problem) return null;
  if (source === 'why' && !mac?.offer) return null;
  const confirmedLine = confirmed
    ? 'Last confirmed values remain visible.'
    : '';
  if (view === 'phone')
    return (
      <div role="status" className={className}>
        Earnings: {loginNotice(problem, 'phone')}
      </div>
    );
  if (!mac?.offer)
    // Still reading, or nothing BloomGauge can run here (a developer build of Darkbloom, a
    // setup running): the reason, and for a missing login the setup card's steps.
    return (
      <div role="status" className={className}>
        <span>
          Earnings:{' '}
          {mac && !mac.login
            ? 'BloomGauge is checking the new Darkbloom login…'
            : `${loginNotice(problem, 'neutral')} ${confirmedLine}`}{' '}
          {mac?.login && mac.reason ? mac.reason : ''}
          {mac?.login && problem === 'missing' && (
            <>
              {' '}
              <SetupStepsLink />
            </>
          )}
        </span>
      </div>
    );
  return (
    <div role="status" className={className}>
      <span>
        Earnings: {loginNotice(problem, 'mac')} {confirmedLine}
      </span>
      <div className="darkbloom-signin-actions">
        <button
          type="button"
          className="darkbloom-signin-button primary"
          disabled={busy}
          onClick={() => void press('start')}
        >
          <LogIn size={15} aria-hidden="true" />
          {busy ? 'Starting…' : SIGNIN_LABEL}
        </button>
        <small>
          Your browser opens so you can approve this Mac. No Terminal needed.
        </small>
      </div>
      {refusal && (
        <p className="darkbloom-signin-refusal" role="alert">
          {refusal}
        </p>
      )}
    </div>
  );
}
