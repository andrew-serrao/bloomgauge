'use client';
import { recordSupportIssue } from '@/lib/support-issues';
import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  restartNote,
  validUpdateStatus,
  type UpdateStatus,
} from '@/lib/update-status';
import {
  appTitle,
  validReleaseNotes,
  type ReleaseNotes,
} from '@/lib/release-notes';
import { useScreenActive } from './app-navigation';
import { countFeature } from '@/lib/feature-counts';
import { LocationSteps } from './update-notice';
import { ActionRow, LinkRow, NavRow, StdRows, SwitchRow } from './std-rows';
import { Button } from '@/components/ui/button';

type NativeWindow = Window & {
  webkit?: {
    messageHandlers?: {
      bloomUpdates?: { postMessage: (value: unknown) => void };
    };
  };
};
const bridge = () =>
  (window as NativeWindow).webkit?.messageHandlers?.bloomUpdates;

export function UpdateSettings({
  onboarding = false,
  embedded = false,
}: {
  onboarding?: boolean;
  /** More › Help's App updates card (beta 56; 1.62 polish: a standard card of rows). */
  embedded?: boolean;
}) {
  const active = useScreenActive();
  const [native, setNative] = useState(false);
  const [state, setState] = useState<UpdateStatus | null>(null);
  // The build's name ("BloomGauge Beta 45 · 1.36.64"), as the window title says it.
  const [notes, setNotes] = useState<ReleaseNotes | null>(null);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const pending = useRef<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clear = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  }, []);
  const send = useCallback(
    (
      action: 'status' | 'check' | 'set-automatic' | 'install-now',
      enabled?: boolean,
    ) => {
      const handler = bridge();
      if (!handler) return;
      clear();
      const requestId = crypto.randomUUID();
      pending.current = requestId;
      setBusy(true);
      setError('');
      timer.current = setTimeout(() => {
        if (pending.current !== requestId) return;
        pending.current = null;
        setBusy(false);
        recordSupportIssue('action', 'help');
        setError(
          'Update settings did not respond. Refresh their status or use Check for Updates in the Mac app menu.',
        );
      }, 10000);
      try {
        handler.postMessage({
          action,
          requestId,
          ...(action === 'set-automatic' ? { enabled } : {}),
        });
      } catch {
        recordSupportIssue('action', 'help');
        clear();
        pending.current = null;
        setBusy(false);
        setError(
          'Could not open update controls. Use Check for Updates in the Mac app menu.',
        );
      }
    },
    [clear],
  );

  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    fetch('/api/release-notes', { cache: 'no-store', signal: control.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: unknown) => {
        if (validReleaseNotes(value)) setNotes(value);
      })
      .catch(() => {
        /* The Mac app's own version stays shown. */
      });
    return () => control.abort();
  }, [active]);
  useEffect(() => {
    if (!active) return;
    setNative(!!bridge());
    const receive = (event: Event) => {
      const value = (event as CustomEvent).detail;
      if (
        !validUpdateStatus(value) ||
        (value.requestId !== null && value.requestId !== pending.current)
      )
        return;
      if (value.status === 'error') recordSupportIssue('action', 'help');
      setState(value);
      if (value.requestId === pending.current) {
        clear();
        pending.current = null;
        setBusy(false);
        setError('');
      }
    };
    const refresh = () => {
      if (!document.hidden && !pending.current) send('status');
    };
    window.addEventListener('bloom-updates-status', receive);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    send('status');
    return () => {
      clear();
      pending.current = null;
      window.removeEventListener('bloom-updates-status', receive);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [active, clear, send]);

  if (onboarding && (!native || state?.available === false)) return null;
  const usable = native && state?.available === true;
  // Restart to update shows below when an update has waited a day (or the local service is down).
  const ready = state?.restartSuggested
    ? 'An update is ready. Restart BloomGauge to install it now.'
    : state?.automaticUpdates
      ? 'An update is ready. BloomGauge installs it and reopens when you’re away or not using it, never during a model change. To install it now, choose Install Update Now in the BloomGauge menu.'
      : 'An update is ready. It installs when you quit BloomGauge, or choose Install Update Now in the BloomGauge menu.';
  const text =
    state?.status === 'ready-to-install'
      ? ready
      : state?.status === 'installing'
        ? 'Installing the update. BloomGauge reopens in a moment.'
        : state?.status === 'update-available'
          ? 'An update is available. Review the Mac update window to install it.'
          : state?.status === 'up-to-date'
            ? 'You’re up to date.'
            : state?.checking
              ? 'Checking for updates…'
              : state?.lastCheck
                ? `Last checked ${new Date(state.lastCheck * 1000).toLocaleString()}`
                : 'No completed update check yet.';
  const showNotes = () =>
    window.dispatchEvent(new Event('bloom-show-release-notes'));
  if (embedded)
    // More › Help (1.62 polish): Check for updates first, the automatic-updates switch beside it
    // (Andrew, Oct 6), then What’s new and the download page, each a row.
    return (
      <section
        className="panel std-card help-panel update-settings-help"
        aria-label="App updates"
      >
        <h2 className="std-card-title">App updates</h2>
        {state && (
          <p className="help-card-line">
            {appTitle(notes, state.installedVersion)}
          </p>
        )}
        {(error || state?.error) && (
          <p className="support-error" role="alert">
            {error || state?.error}
          </p>
        )}
        {native && error && (
          <Button
            variant="outline"
            className="help-card-button"
            disabled={busy}
            onClick={() => send('status')}
          >
            Refresh update status
          </Button>
        )}
        {usable ? (
          <LocationSteps location={state.location} />
        ) : native && !state ? (
          <p className="help-card-text" role="status">
            Reading update settings…
          </p>
        ) : (
          <p className="help-card-text">
            {/* One line (Oct 30 pass); the Download page row below covers a by-hand install. */}
            On your Mac: <strong>Check for Updates…</strong> in the BloomGauge menu.
          </p>
        )}
        <StdRows foot={!usable}>
          {usable && (
            <ActionRow
              label="Check for updates"
              line={<span role="status">{text}</span>}
              action="Check"
              actionLabel="Check for updates"
              disabled={busy || !state.canCheck || state.checking}
              onAction={() => {
                countFeature('action.update_check');
                send('check');
              }}
            />
          )}
          {usable && state.restartSuggested && (
            <div className="std-row std-action-row">
              <span className="std-row-text">
                <strong>Install it now</strong>
                <small>{restartNote}</small>
              </span>
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => send('install-now')}
              >
                Restart to update
              </Button>
            </div>
          )}
          {usable && (
            <SwitchRow
              label="Update BloomGauge automatically"
              line="Checks every hour and installs when you’re away, never during a model switch. Darkbloom keeps serving."
              checked={state.automaticUpdates}
              disabled={busy}
              onChange={(on) => send('set-automatic', on)}
            >
              {!state.automaticUpdates &&
                (state.automaticChecks
                  ? 'Off: BloomGauge tells you about new versions but doesn’t install them.'
                  : 'Off: BloomGauge doesn’t check by itself. Use Check above.')}
            </SwitchRow>
          )}
          <NavRow label="What’s new" onClick={showNotes} />
          <LinkRow
            label="Download page"
            line="The latest BloomGauge, to install by hand."
            href="https://bloomgauge.io/#release"
          />
        </StdRows>
      </section>
    );
  return (
    <section
      className={`update-settings ${onboarding ? 'update-settings-inline' : 'panel'}`}
      aria-label="App updates"
    >
      <div className="update-heading">
        <RefreshCw size={18} aria-hidden="true" />
        <h3>{onboarding ? 'Stay up to date.' : 'App updates'}</h3>
        {state && <span>{appTitle(notes, state.installedVersion)}</span>}
      </div>
      {usable ? (
        <>
          {/* Outside Applications, Sparkle can't (or may not) update the app: how to move it. */}
          <LocationSteps location={state.location} />
          <label className="update-option">
            <input
              type="checkbox"
              checked={state.automaticUpdates}
              disabled={busy}
              onChange={(e) => send('set-automatic', e.target.checked)}
            />
            <span>
              Update BloomGauge automatically
              <small>
                Checks about every hour and installs new versions by itself
                when you’re away or not using BloomGauge, never during a model
                switch or warm-up. Darkbloom keeps serving while BloomGauge
                reopens. Your privacy choices stay separate.
              </small>
            </span>
          </label>
          {!onboarding && (
            <div className="update-actions">
              <button
                type="button"
                className="small-button"
                disabled={busy || !state.canCheck || state.checking}
                onClick={() => {
                  countFeature('action.update_check');
                  send('check');
                }}
              >
                Check for updates
              </button>
              <p role="status">{text}</p>
            </div>
          )}
          {state.restartSuggested && (
            <div className="update-actions">
              <button
                type="button"
                className="action"
                disabled={busy}
                onClick={() => send('install-now')}
              >
                Restart to update
              </button>
              <p>{restartNote}</p>
            </div>
          )}
          {!onboarding && !state.automaticUpdates && (
            <p className="footnote">
              {state.automaticChecks
                ? 'BloomGauge checks for updates and tells you about them, but doesn’t install them by itself. Turn on Update BloomGauge automatically to have it install them for you.'
                : 'Automatic updates are off. Use the button above whenever you want to check.'}
            </p>
          )}
        </>
      ) : native && !state ? (
        <p role="status">Reading update settings…</p>
      ) : (
        <p>
          On your Mac: <strong>Check for Updates…</strong> in the BloomGauge menu.
        </p>
      )}
      {(error || state?.error) && (
        <p className="support-error" role="alert">
          {error || state?.error}
        </p>
      )}
      {native && error && (
        <button
          type="button"
          className="small-button"
          disabled={busy}
          onClick={() => send('status')}
        >
          Refresh update status
        </button>
      )}
      {!onboarding && (
        <div className="update-actions">
          <button type="button" className="small-button" onClick={showNotes}>
            What’s new
          </button>
          <a
            className="text-link"
            href="https://bloomgauge.io/#release"
            target="_blank"
            rel="noreferrer"
          >
            Download page ↗
          </a>
        </div>
      )}
    </section>
  );
}
