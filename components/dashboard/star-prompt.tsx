'use client';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { Star, X } from 'lucide-react';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useOneTimeTurn, useOverviewCardsShowing } from '@/lib/overview-cards';
import {
  getServerSupportIssues,
  getSupportIssues,
  subscribeSupportIssues,
} from '@/lib/support-issues';
import {
  readLocalStarChoice,
  shouldShowStarPrompt,
  starPromptLocalKey,
  starPromptText,
  validStarPromptStatus,
  writeLocalStarChoice,
  type LocalStarChoice,
  type StarPromptAction,
  type StarPromptStatus,
} from '@/lib/star-prompt';
import { bloomGitHubRepo } from '@/lib/website-links';

// Let Overview's other cards load first, so this one never shows before (or instead of) them.
const SETTLE_MS = 8_000;
const POLL_MS = 120_000;

function recalled(): LocalStarChoice | null {
  try {
    return readLocalStarChoice(localStorage.getItem(starPromptLocalKey));
  } catch {
    return null;
  }
}

function remember(choice: LocalStarChoice) {
  try {
    localStorage.setItem(starPromptLocalKey, writeLocalStarChoice(choice));
  } catch {
    /* The Mac keeps the choice; this copy is only a fallback. */
  }
}

/**
 * Close the star card for good: on the Mac, so the phone agrees and it survives restarts,
 * and in this browser in case the Mac can't be reached. The first choice is kept, as on the
 * Mac. Also used by the About page's Star on GitHub link. Resolves with the Mac's reply.
 */
export async function saveStarChoice(
  action: StarPromptAction,
): Promise<StarPromptStatus | null> {
  const earlier = recalled();
  if (earlier?.saved) return null;
  const choice = earlier?.action ?? action;
  if (!earlier) remember({ action: choice, saved: false });
  try {
    const response = await fetch('/api/star-prompt', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': 'star-prompt',
      },
      body: JSON.stringify({ action: choice }),
      // The phone may put the page away as GitHub opens.
      keepalive: true,
      signal: AbortSignal.timeout(10_000),
    });
    const value: unknown = await response.json();
    if (!response.ok || !validStarPromptStatus(value) || !value.closed)
      return null;
    remember({ action: choice, saved: true });
    return value;
  } catch {
    return null; // Closed in this browser; sent again the next time the dashboard opens.
  }
}

/** "Enjoying BloomGauge?": once, at the bottom of Overview. No counts, no pop-up. */
export function StarPrompt({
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
  const [closedHere, setClosedHere] = useState(() => recalled() !== null);
  const [status, setStatus] = useState<StarPromptStatus | null>(null);
  const [settled, setSettled] = useState(false);
  const watching = active && earning && pageVisible && !closedHere;

  useEffect(() => {
    // A choice the Mac didn't get last time.
    const local = recalled();
    if (local && !local.saved) void saveStarChoice(local.action);
  }, []);

  useEffect(() => {
    // Each return to Overview waits again, while the other cards load their own state.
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
        const response = await fetch('/api/star-prompt', {
          cache: 'no-store',
          signal: AbortSignal.timeout(10_000),
        });
        const value: unknown = await response.json();
        if (!stopped)
          setStatus(response.ok && validStarPromptStatus(value) ? value : null);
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

  function close(action: StarPromptAction) {
    void saveStarChoice(action).then((value) => {
      if (value) setStatus(value);
    });
    // After the click's default action: a link taken out of the page mid-click doesn't open.
    window.setTimeout(() => setClosedHere(true), 0);
  }

  const wanted =
    settled &&
    shouldShowStarPrompt({
      status,
      closedHere,
      earning: watching,
      otherCards,
      problemPrompt: prompt !== null,
    });
  // One one-time card on screen at a time (lib/overview-cards).
  const turn = useOneTimeTurn('star-prompt', wanted);
  if (!turn) return null;
  return (
    <section className="star-prompt" aria-label={starPromptText.title}>
      <Star size={18} aria-hidden="true" />
      <p>
        <strong>{starPromptText.title}</strong> {starPromptText.body}
      </p>
      <div className="star-prompt-actions">
        <a
          className="star-prompt-star"
          href={bloomGitHubRepo}
          target="_blank"
          rel="noopener noreferrer"
          referrerPolicy="no-referrer"
          onClick={() => close('star')}
        >
          {starPromptText.star} <span aria-hidden="true">↗</span>
        </a>
        <button
          type="button"
          className="star-prompt-later"
          onClick={() => close('dismiss')}
        >
          {starPromptText.notNow}
        </button>
      </div>
      <button
        type="button"
        className="star-prompt-close"
        aria-label="Close, and don’t show this again"
        title="Don’t show this again"
        onClick={() => close('dismiss')}
      >
        <X size={15} aria-hidden="true" />
      </button>
    </section>
  );
}
