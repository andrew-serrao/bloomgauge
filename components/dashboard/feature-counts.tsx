'use client';
// "Anonymous usage data" in the app (Andrew, Oct 2 23:05 and Oct 3): feature counts
// (native/feature_counts.py, lib/feature-counts.ts) and pay summaries (native/pay_sharing.py).
// Here: the one switch in More → Settings → Privacy for both (lib/usage-data.ts), and the quiet
// ask on an updated Mac, each with the developer's note and a thank-you after a yes. A new
// install agrees to both on the setup screen (its consent line).
import { useEffect, useState, useSyncExternalStore } from 'react';
import { Check, ChartNoAxesColumn } from 'lucide-react';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { useOneTimeTurn, useOverviewCardsShowing } from '@/lib/overview-cards';
import {
  getServerSupportIssues,
  getSupportIssues,
  subscribeSupportIssues,
} from '@/lib/support-issues';
import {
  FEATURE_COUNTS_PRIVACY_URL,
  applyFeatureCountsView,
  featureCountsCopy,
  readFeatureCountsView,
  sendFeatureCounts,
  type FeatureCountsView,
} from '@/lib/feature-counts';
import {
  THANKS_MS,
  claimThanks,
  readUsageData,
  setUsageData,
  type UsageDataSwitch,
} from '@/lib/usage-data';
import { developerNote, developerNoteShort } from '@/lib/usage-retention';

/** The thank-you after a yes: a check and one short line, gone after THANKS_MS. */
function useThanks() {
  const [thanking, setThanking] = useState(false);
  useEffect(() => {
    if (!thanking) return;
    const timer = window.setTimeout(() => setThanking(false), THANKS_MS);
    return () => window.clearTimeout(timer);
  }, [thanking]);
  // Once in this browser, ever (lib/usage-data.ts claimThanks).
  const thank = () => {
    if (claimThanks()) setThanking(true);
  };
  return [thanking, thank] as const;
}

/** More → Settings → Privacy: the one switch for anonymous usage data (lib/usage-data.ts), the
 * section's first row, its line the Learn more link and the developer's note. On while
 * either part is on; on turns both on, off turns both off. The phone may only turn it off. Read
 * again each time the screen shows (the quiet ask on Overview may have answered it). */
export function FeatureCountsSetting() {
  const active = useScreenActive();
  const [value, setValue] = useState<UsageDataSwitch | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  const [thanking, thank] = useThanks();
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    void readUsageData(control.signal).then((next) => {
      if (!control.signal.aborted && (next.counts || next.pay)) setValue(next);
    });
    return () => control.abort();
  }, [active]);
  if (!value?.available) return null;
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
          void setUsageData(on, value).then(
            ({ value: next, error: refused }) => {
              setBusy(false);
              setValue(next);
              if (next.counts) applyFeatureCountsView(next.counts);
              setError(refused);
              if (on && next.on && !refused) thank();
            },
          );
        }}
      />
      <span>
        <strong>{featureCountsCopy.title}</strong>
        <small>
          {value.payOff
            ? featureCountsCopy.payOff
            : featureCountsCopy.includesPay}{' '}
          <a
            className="text-link"
            href={FEATURE_COUNTS_PRIVACY_URL}
            target="_blank"
            rel="noreferrer"
          >
            {featureCountsCopy.more} ↗
          </a>{' '}
          {error}
        </small>
        <small className="usage-data-note">{developerNoteShort}</small>
        {thanking && (
          <small className="usage-data-thanks" role="status">
            <Check size={14} aria-hidden="true" /> {featureCountsCopy.thanks}
          </small>
        )}
      </span>
    </label>
  );
}

// The ask follows Add another Mac's card: settle on Overview first, then read now and then.
const SETTLE_MS = 8_000;
const POLL_MS = 120_000;

/**
 * The quiet ask on an updated Mac (Andrew, Oct 2: "soften it... Don't make a scene out of
 * it"): one small line, ahead of the star and Add another Mac cards in Overview's one-time
 * cards (Andrew, Oct 7). The Mac says when it may show and what it asks about (`ask`,
 * `askFor`: whichever of these counts and pay summaries has no answer yet and isn't on
 * already, its turn, never on the phone); the page adds the other cards' rules: earning,
 * no problem or setup card, one card at a time. One ask covers both (Andrew, Oct 3 11:48: one
 * agreement); pay summaries alone ask about BloomGauge's estimates. Sure turns on what it asked
 * about (counting and sending start only then) and thanks once the Mac saved it; No thanks
 * turns it off, never asked again. Ignored or not saved, nothing changes and it may show again.
 */
export function UsageDataAsk({
  active,
  earning,
}: {
  /** Overview is the screen on show. */
  active: boolean;
  /** Fresh live readings: provider online, earnings confirmed and recent. */
  earning: boolean;
}) {
  const pageVisible = usePageVisible();
  const otherCards = useOverviewCardsShowing();
  const { prompt } = useSyncExternalStore(
    subscribeSupportIssues,
    getSupportIssues,
    getServerSupportIssues,
  );
  const [view, setView] = useState<FeatureCountsView | null>(null),
    [answered, setAnswered] = useState(false),
    [settled, setSettled] = useState(false);
  const [thanking, thank] = useThanks();
  const watching = active && earning && pageVisible && !answered;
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
    const control = new AbortController();
    const load = () =>
      void readFeatureCountsView(control.signal).then((value) => {
        if (!control.signal.aborted) setView(value);
      });
    load();
    const timer = window.setInterval(load, POLL_MS);
    return () => {
      control.abort();
      window.clearInterval(timer);
    };
  }, [watching, settled]);
  function answer(on: boolean) {
    if (!view) return;
    setAnswered(true);
    void sendFeatureCounts({ action: 'answer', on, for: view.askFor }).then(
      ({ view: next }) => {
        if (!next) {
          setAnswered(false); // not saved: nothing changed, and the ask may show again
          return;
        }
        applyFeatureCountsView(next);
        // Sure, once the Mac saved it: a brief thank-you in its place. Nothing on No thanks.
        if (on) thank();
      },
    );
  }
  const wanted =
    thanking ||
    (watching && settled && !!view?.ask && otherCards === 0 && prompt === null);
  // One one-time card on screen at a time (lib/overview-cards).
  const turn = useOneTimeTurn('usage-data-ask', wanted);
  if (!turn) return null;
  if (thanking)
    return (
      <section
        className="add-mac-card usage-data-ask usage-data-thanks"
        role="status"
      >
        <Check size={18} aria-hidden="true" />
        <p>{featureCountsCopy.thanks}</p>
      </section>
    );
  if (!view) return null;
  // Pay summaries alone: the estimates; otherwise the app as a whole.
  const question = view.askFor.includes('counts')
    ? featureCountsCopy.ask
    : featureCountsCopy.askEstimates;
  return (
    <section className="add-mac-card usage-data-ask" aria-label={question}>
      <ChartNoAxesColumn size={18} aria-hidden="true" />
      <p>
        {question}{' '}
        <a
          className="text-link"
          href={FEATURE_COUNTS_PRIVACY_URL}
          target="_blank"
          rel="noreferrer"
        >
          {featureCountsCopy.more} ↗
        </a>
        <small className="usage-data-note">{developerNote}</small>
      </p>
      <div className="add-mac-card-actions">
        <button
          type="button"
          className="add-mac-card-add"
          onClick={() => answer(true)}
        >
          {featureCountsCopy.sure}
        </button>
        <button
          type="button"
          className="add-mac-card-later"
          onClick={() => answer(false)}
        >
          {featureCountsCopy.noThanks}
        </button>
      </div>
    </section>
  );
}
