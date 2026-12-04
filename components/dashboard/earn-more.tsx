'use client';
import { useEffect, useState } from 'react';
import { Sparkles, X } from 'lucide-react';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useOneTimeTurn, useOverviewCardsShowing } from '@/lib/overview-cards';
import {
  earnMoreCopy,
  shouldShowEarnMore,
  validEarnMoreStatus,
  type EarnMoreAction,
  type EarnMoreStatus,
} from '@/lib/earn-more';

// Let Overview's other cards load first, so this one never shows before (or instead of) them.
const SETTLE_MS = 8_000;
const POLL_MS = 120_000;

/** Closes the card for good on the Mac (Turn on also turns the Manager and Keep my model
 * loaded on there). Resolves with the Mac's reply, or null when it couldn't be reached. */
async function saveEarnMore(
  action: EarnMoreAction,
): Promise<EarnMoreStatus | null> {
  try {
    const response = await fetch('/api/earn-more', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': 'earn-more',
      },
      body: JSON.stringify({ action }),
      signal: AbortSignal.timeout(10_000),
    });
    const value: unknown = await response.json();
    return response.ok && validEarnMoreStatus(value) && value.closed
      ? value
      : null;
  } catch {
    return null;
  }
}

/** "Earn more on this Mac?": once, after an existing provider's first earning day. */
export function EarnMoreCard({
  active,
}: {
  /** Overview is the screen on show. */
  active: boolean;
}) {
  const pageVisible = usePageVisible();
  const otherCards = useOverviewCardsShowing();
  const [status, setStatus] = useState<EarnMoreStatus | null>(null);
  const [settled, setSettled] = useState(false);
  const [closedHere, setClosedHere] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const watching = active && pageVisible && !closedHere;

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
    let stopped = false;
    async function load() {
      try {
        const response = await fetch('/api/earn-more', {
          cache: 'no-store',
          signal: AbortSignal.timeout(10_000),
        });
        const value: unknown = await response.json();
        if (!stopped)
          setStatus(response.ok && validEarnMoreStatus(value) ? value : null);
      } catch {
        if (!stopped) setStatus(null); // Optional: it just stays away.
      }
    }
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [watching, settled]);

  async function close(action: EarnMoreAction) {
    setBusy(true);
    const value = await saveEarnMore(action);
    if (value) setStatus(value);
    // Not reached: the card stays away for this visit and asks again next time.
    setClosedHere(true);
    setBusy(false);
  }

  const wanted = settled && shouldShowEarnMore({ status, otherCards });
  const turn = useOneTimeTurn('earn-more', wanted);
  if (!turn) return null;
  return (
    <section className="star-prompt earn-more" aria-label={earnMoreCopy.title}>
      <Sparkles size={18} aria-hidden="true" />
      <p>
        <strong>{earnMoreCopy.title}</strong>{' '}
        {confirming ? earnMoreCopy.confirm : earnMoreCopy.body}
      </p>
      <div className="star-prompt-actions">
        {confirming ? (
          <>
            <button
              type="button"
              className="star-prompt-star"
              disabled={busy}
              onClick={() => void close('turn-on')}
            >
              {busy ? 'Turning on…' : earnMoreCopy.yes}
            </button>
            <button
              type="button"
              className="star-prompt-later"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              {earnMoreCopy.cancel}
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              className="star-prompt-star"
              onClick={() => setConfirming(true)}
            >
              {earnMoreCopy.turnOn}
            </button>
            <button
              type="button"
              className="star-prompt-later"
              disabled={busy}
              onClick={() => void close('dismiss')}
            >
              {earnMoreCopy.notNow}
            </button>
          </>
        )}
      </div>
      <button
        type="button"
        className="star-prompt-close"
        aria-label="Close, and don’t show this again"
        title="Don’t show this again"
        disabled={busy}
        onClick={() => void close('dismiss')}
      >
        <X size={15} aria-hidden="true" />
      </button>
    </section>
  );
}
