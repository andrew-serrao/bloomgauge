'use client';
import { useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  chosenBytes,
  lastRemoval,
  readRemoval,
  removalSteps,
  removeRequest,
  size,
  trashLabel,
  type RemovalView,
} from '@/lib/darkbloom-remove';
import { postSetup } from '@/lib/darkbloom-consent';
import { forgetShared } from '@/lib/shared-get';
import { ActionRow, StdCard, StdRows } from './std-rows';

/** More → This Mac, last (pass 2: after Hardware and Energy): what's on this Mac, and "Remove
 * Darkbloom from this Mac…" with a confirmation, as the kit's card with one action row. Mac
 * only (the phone gets 404 from the route). */
export function DarkbloomScreen({ active }: { active: boolean }) {
  const [view, setView] = useState<RemovalView | null>(null),
    [missing, setMissing] = useState(false),
    [error, setError] = useState(''),
    [confirming, setConfirming] = useState(false),
    [chosen, setChosen] = useState<ReadonlySet<string>>(new Set()),
    [sentAt, setSentAt] = useState<number | null>(null),
    [busy, setBusy] = useState(false),
    [version, setVersion] = useState(0);
  const removing =
    sentAt != null && !(view?.last && view.last.at >= sentAt - 5);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const response = await fetch('/api/darkbloom-setup/remove', {
          cache: 'no-store',
          signal: control.signal,
        });
        if (response.status === 404 || response.status === 403) {
          setMissing(true);
          return;
        }
        if (!response.ok) throw Error('BloomGauge couldn’t check Darkbloom.');
        const value = readRemoval(await response.json());
        if (!value) throw Error('BloomGauge received an incomplete answer.');
        setView(value);
        setError('');
      } catch (e) {
        if (!control.signal.aborted)
          setError(e instanceof Error ? e.message : 'Reconnecting…');
      }
      // While a removal runs, look again every 3 s; otherwise once a minute.
      if (!control.signal.aborted)
        timer = setTimeout(read, removing ? 3000 : 60000);
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, version, removing]);
  if (missing)
    return (
      <StdCard title="Darkbloom" className="darkbloom-remove">
        <p className="darkbloom-setup-intro">Do this on the Mac.</p>
      </StdCard>
    );
  const present =
    !!view && (view.installed !== 'absent' || view.trash.length > 0);
  const status = !view
    ? 'Checking Darkbloom on this Mac…'
    : view.installed === 'absent' && !view.trash.length
      ? 'Darkbloom isn’t installed on this Mac. Earnings → Overview sets it up.'
      : view.installed === 'verified'
        ? `Darkbloom is installed, signed by Eigen Labs.${view.running ? ' It’s running.' : ' It isn’t running.'}${view.linked ? ' This Mac is signed in.' : ''}`
        : view.installed === 'unverified'
          ? 'Darkbloom is installed, but it isn’t signed the way BloomGauge expects (for example a developer build), so BloomGauge doesn’t run it.'
          : 'Darkbloom’s files are on this Mac.';
  const last = view ? lastRemoval(view) : null;
  const extra = view ? chosenBytes(view, chosen) : 0;
  return (
    <StdCard title="Darkbloom" className="darkbloom-remove">
      <StdRows>
        <ActionRow
          label="Darkbloom on this Mac"
          line={status}
          action={present && !confirming && !removing ? 'Remove…' : undefined}
          actionLabel="Remove Darkbloom from this Mac…"
          onAction={() => {
            setConfirming(true);
            setChosen(new Set());
          }}
        >
          {removing && (
            <p role="status">
              Removing Darkbloom… BloomGauge stops it first, which can take a
              few minutes while it finishes a request.
            </p>
          )}
          {!removing && last && sentAt != null && <p role="status">{last}</p>}
        </ActionRow>
      </StdRows>
      {view && confirming && (
        <div
          className="darkbloom-remove-confirm"
          role="dialog"
          aria-labelledby="darkbloom-remove-title"
        >
          <h3 id="darkbloom-remove-title">Remove Darkbloom from this Mac?</h3>
          {removalSteps(view).map((line) => (
            <p key={line} className="darkbloom-setup-intro">
              {line}
            </p>
          ))}
          <ul className="darkbloom-trash">
            {view.trash.map((path) => (
              <li key={path}>
                <code>{path}</code>
                <small>{trashLabel(path)}</small>
              </li>
            ))}
          </ul>
          {view.models.length > 0 && (
            <fieldset>
              <legend>Also move downloaded models to the Trash</legend>
              {view.models.map((m) => (
                <label key={m.name} className="setup-option">
                  <input
                    type="checkbox"
                    checked={chosen.has(m.name)}
                    disabled={busy}
                    onChange={(e) => {
                      const next = new Set(chosen);
                      if (e.target.checked) next.add(m.name);
                      else next.delete(m.name);
                      setChosen(next);
                    }}
                  />
                  <span>
                    {m.label} · {size(m.bytes)}
                    {m.id && <small>{m.id}</small>}
                  </span>
                </label>
              ))}
              <p className="footnote">
                Unticked models stay on this Mac, ready if you set Darkbloom up
                again.
              </p>
            </fieldset>
          )}
          <p className="footnote">
            Earnings history in BloomGauge stays. Your Darkbloom account and its
            balance aren’t touched.
          </p>
          <div className="darkbloom-ready-actions">
            <button
              type="button"
              className="darkbloom-danger"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                setError('');
                try {
                  await postSetup(
                    '/api/darkbloom-setup/remove',
                    removeRequest(crypto.randomUUID(), [...chosen]),
                  );
                  forgetShared('/api/darkbloom-setup');
                  setSentAt(Date.now() / 1000);
                  setConfirming(false);
                  setVersion((n) => n + 1);
                } catch (e) {
                  setError(
                    e instanceof Error
                      ? e.message
                      : 'Darkbloom couldn’t be removed. Try again.',
                  );
                } finally {
                  setBusy(false);
                }
              }}
            >
              <Trash2 size={15} />
              {busy
                ? 'Moving to the Trash…'
                : extra > 0
                  ? `Move to Trash (with ${size(extra)} of models)`
                  : 'Move to Trash'}
            </button>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
    </StdCard>
  );
}
