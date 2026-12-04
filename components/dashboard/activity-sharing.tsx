'use client';
// Detailed usage data (native/activity_sharing.py, lib/activity-sharing.ts): the switch in
// More → Settings → Privacy and the one-time notice on Overview for an updated Mac. On by default
// for everyone (Andrew, Oct 28: "turn everyone on"); a Mac that said no to another kind of sharing
// before sends nothing until its notice has been on screen. A new install agrees on the setup
// screen. Pseudonymous, never "anonymous".
import { useEffect, useState } from 'react';
import { Check, ListChecks } from 'lucide-react';
import { useAppNavigation } from './app-navigation';
import { PRIVACY_PLACE, PRIVACY_TARGET } from '@/lib/privacy';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { useOneTimeTurn, useOverviewCardsShowing } from '@/lib/overview-cards';
import {
  activityCopy,
  activityPrivacyUrl,
  requestActivitySharing,
  type ActivitySharingStatus,
} from '@/lib/activity-sharing';
import { privacyLine } from '@/lib/network-counts';
import { noteNetworkCounts } from './use-network-counts';

const NOT_SAVED = 'Could not save. Try again.';

/** More → Settings → Privacy: the switch. The phone may only turn it off. */
export function ActivitySharingSetting() {
  const active = useScreenActive();
  const [value, setValue] = useState<ActivitySharingStatus | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  useEffect(() => {
    if (!active) return;
    let live = true;
    void requestActivitySharing().then(({ status }) => {
      if (live && status) {
        setValue(status);
        noteNetworkCounts(status.network);
      }
    });
    return () => {
      live = false;
    };
  }, [active]);
  if (!value?.available) return null;
  const line = value.on ? privacyLine(value.network) : null;
  return (
    <label className="support-auto-setting privacy-row">
      <input
        type="checkbox"
        role="switch"
        aria-checked={value.on}
        checked={value.on}
        disabled={busy}
        onChange={(event) => {
          const on = event.target.checked;
          setBusy(true);
          setError('');
          void requestActivitySharing({ enabled: on }).then(({ status, error: refused }) => {
            setBusy(false);
            if (status) setValue(status);
            else setError(refused || NOT_SAVED);
          });
        }}
      />
      <span>
        <strong>{activityCopy.title}</strong>
        <small>
          {activityCopy.short}{' '}
          <a className="text-link" href={activityPrivacyUrl} target="_blank" rel="noreferrer">
            {activityCopy.whatsSent} ↗
          </a>{' '}
          {value.test && value.on ? activityCopy.test : ''} {error}
        </small>
        {line && (
          <small className={`network-line network-line-${line.state}`}>
            <span className="network-pill">{line.pill}</span> {line.text}
            {line.progress && (
              <span className="network-progress" aria-label={line.progress.label}>
                <i style={{ width: `${Math.round(line.progress.share * 100)}%` }} />
              </span>
            )}
            {line.progress && <span className="network-progress-label">{line.progress.label}</span>}
          </small>
        )}
      </span>
    </label>
  );
}

const SETTLE_MS = 8_000;
const POLL_MS = 120_000;

/** The one-time notice on Overview: shows while the Mac says so (`ask`: on by default and not yet
 * seen, its turn in line, never on the phone), Overview is on screen, and no attention card is
 * up. Once on screen it tells the Mac (`notice`: sending may start) and stays until Got it or
 * Turn off. Ignored before it shows, nothing is sent and it may show again. */
export function ActivitySharingAsk({ active }: { active: boolean }) {
  const pageVisible = usePageVisible();
  const otherCards = useOverviewCardsShowing();
  const { navigate } = useAppNavigation();
  const [view, setView] = useState<ActivitySharingStatus | null>(null),
    [held, setHeld] = useState<ActivitySharingStatus | null>(null),
    [closed, setClosed] = useState(false),
    [settled, setSettled] = useState(false),
    [error, setError] = useState(''),
    [offNote, setOffNote] = useState(false);
  const watching = active && pageVisible && !held && !closed;
  useEffect(() => {
    if (!watching) return;
    const timer = window.setTimeout(() => setSettled(true), SETTLE_MS);
    return () => {
      window.clearTimeout(timer);
      setSettled(false);
    };
  }, [watching]);
  useEffect(() => {
    if (!watching || !settled) return;
    let live = true;
    const load = () =>
      void requestActivitySharing().then(({ status }) => {
        if (live) setView(status);
      });
    load();
    const timer = window.setInterval(load, POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [watching, settled]);
  useEffect(() => {
    if (!offNote) return;
    const timer = window.setTimeout(() => setOffNote(false), 4_000);
    return () => window.clearTimeout(timer);
  }, [offNote]);
  const wanted =
    offNote || (!!held && !closed) || (watching && settled && !!view?.ask && otherCards === 0);
  const turn = useOneTimeTurn('activity-sharing-ask', wanted);
  useEffect(() => {
    if (!turn || held || closed || !view?.ask) return;
    const shown = view;
    // Its turn: tell the Mac it is on screen (a Mac held after an earlier no may send from
    // here), then show it. Not saved, it doesn't show.
    void requestActivitySharing({ notice: true }).then(({ status }) => {
      if (status) setHeld(shown);
    });
  }, [turn, held, closed, view]);
  function turnOff() {
    setError('');
    void requestActivitySharing({ enabled: false }).then(({ status, error: refused }) => {
      if (status && !status.on) {
        setClosed(true);
        setOffNote(true);
      } else setError(refused || NOT_SAVED);
    });
  }
  if (!turn) return null;
  if (offNote)
    return (
      <section className="add-mac-card usage-data-ask usage-data-thanks" role="status">
        <Check size={18} aria-hidden="true" />
        <p>{activityCopy.offNote}</p>
      </section>
    );
  if (!held || closed) return null;
  const changed = held.noticeKind === 'changed';
  return (
    <section
      className="add-mac-card usage-data-ask activity-ask"
      aria-label={changed ? activityCopy.changedTitle : activityCopy.noticeTitle}
    >
      <ListChecks size={18} aria-hidden="true" />
      <p>
        <strong>{changed ? activityCopy.changedTitle : activityCopy.noticeTitle}</strong>{' '}
        {activityCopy.notice}
        {changed ? activityCopy.changedTail : held.past ? activityCopy.newTail : ''}
        <small className="usage-data-note">
          {activityCopy.noticePrivacy}{' '}
          <button type="button" className="text-link" onClick={() => navigate(PRIVACY_TARGET)}>
            {PRIVACY_PLACE} →
          </button>{' '}
          <a className="text-link" href={activityPrivacyUrl} target="_blank" rel="noreferrer">
            {activityCopy.whatsSent} ↗
          </a>{' '}
          {error}
        </small>
      </p>
      <div className="add-mac-card-actions">
        <button type="button" className="add-mac-card-add" onClick={() => setClosed(true)}>
          {activityCopy.gotIt}
        </button>
        <button type="button" className="add-mac-card-later" onClick={turnOff}>
          {activityCopy.turnOff}
        </button>
      </div>
    </section>
  );
}
