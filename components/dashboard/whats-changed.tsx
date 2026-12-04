'use client';
import { useEffect, useId, useRef, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { sharedGet } from '@/lib/shared-get';
import { countFeature } from '@/lib/feature-counts';
import { GuardianWhy } from './optional-parts';
import { useScreenActive } from './app-navigation';
import {
  earlierChangedId,
  earlierUseKeys,
  keepEarningScope,
  markLocalSeen,
  readLocalSeen,
  shouldShowWhatsChanged,
  showEarlierChanges,
  showPreviousChanges,
  validWhatsChangedStatus,
  WHATS_CHANGED_EVENT,
  whatsChangedId,
  whatsChangedLocalKey,
  whatsChangedSections,
  whatsChangedTitle,
  type WhatsChangedStatus,
} from '@/lib/whats-changed';

/** Ask the "What's changed" card to open (the link next to "What it does"). */
export function showWhatsChanged() {
  countFeature('action.whats_changed_opened');
  window.dispatchEvent(new Event(WHATS_CHANGED_EVENT));
}

/** Got it in one place closes the card in the other (My Macs and Control → Now). */
const WHATS_CHANGED_CLOSED_EVENT = 'bloom-whats-changed-closed';

/** One-time card at the top of Control → Now after an update, and at the top of My Macs, where
 * people land (1.62 polish). Both read the same saved 'seen'. */
export function WhatsChanged() {
  const [open, setOpen] = useState(false);
  // Manager on or off decides what changed for this Mac (null: not known yet).
  const [scope, setScope] = useState<string | null>(null);
  // The card before this one, for a Mac that never closed it (showEarlierChanges).
  const [earlier, setEarlier] = useState(false);
  // Earlier cards (beta 53's, beta 52's) for a Mac that skipped one or never closed it
  // (showPreviousChanges), newest first.
  const [previous, setPrevious] = useState<string[]>([]);
  const card = useRef<HTMLElement>(null);
  // Two copies (My Macs and Control → Now) never share a heading id.
  const titleId = useId();
  // The What's changed link opens the card on its own screen only, not the other copy too.
  const screenActive = useScreenActive();
  const onScreen = useRef(screenActive);
  useEffect(() => {
    onScreen.current = screenActive;
  }, [screenActive]);
  useEffect(() => {
    let cancelled = false;
    sharedGet('/api/optimizer/control', 2500)
      .then((value) => {
        if (!cancelled) setScope(keepEarningScope(value));
      })
      .catch(() => {
        /* The card reads for a Mac without the Manager. */
      });
    void (async () => {
      let server: WhatsChangedStatus | null = null;
      try {
        const response = await fetch('/api/whats-changed', {
          cache: 'no-store',
          signal: AbortSignal.timeout(8000),
        });
        const value: unknown = await response.json();
        if (response.ok && validWhatsChangedStatus(value)) server = value;
      } catch {
        /* Fall back to this browser's memory. */
      }
      if (cancelled) return;
      let localSeen: string[] = [];
      let earlierUseHere = false;
      try {
        localSeen = readLocalSeen(localStorage.getItem(whatsChangedLocalKey));
        earlierUseHere = earlierUseKeys.some(
          (key) => localStorage.getItem(key) !== null,
        );
      } catch {
        /* Optional storage. */
      }
      setEarlier(showEarlierChanges(server, localSeen));
      setPrevious(showPreviousChanges(server, localSeen));
      if (shouldShowWhatsChanged({ server, localSeen, earlierUseHere }))
        setOpen(true);
    })();
    return () => {
      cancelled = true;
    };
  }, []);
  useEffect(() => {
    const show = () => {
      if (!onScreen.current) return;
      setOpen(true);
      requestAnimationFrame(() =>
        card.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }),
      );
    };
    const closed = () => {
      setOpen(false);
      setEarlier(false);
      setPrevious([]);
    };
    window.addEventListener(WHATS_CHANGED_EVENT, show);
    window.addEventListener(WHATS_CHANGED_CLOSED_EVENT, closed);
    return () => {
      window.removeEventListener(WHATS_CHANGED_EVENT, show);
      window.removeEventListener(WHATS_CHANGED_CLOSED_EVENT, closed);
    };
  }, []);
  function dismiss() {
    setOpen(false);
    // Closing a card that showed earlier cards' sections closes those too.
    const ids = [
      ...(earlier ? [earlierChangedId] : []),
      ...previous,
      whatsChangedId,
    ];
    try {
      let seen = localStorage.getItem(whatsChangedLocalKey);
      for (const id of ids) seen = markLocalSeen(seen, id);
      localStorage.setItem(whatsChangedLocalKey, seen ?? '[]');
    } catch {
      /* The Mac still remembers it below. */
    }
    for (const id of ids)
      void fetch('/api/whats-changed', {
        method: 'POST',
        cache: 'no-store',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'whats-changed',
        },
        body: JSON.stringify({ action: 'seen', id }),
      }).catch(() => {
        /* Closed in this browser; it may show once more on another device. */
      });
    setEarlier(false);
    setPrevious([]);
    window.dispatchEvent(new Event(WHATS_CHANGED_CLOSED_EVENT));
  }
  if (!open) return null;
  return (
    <section
      ref={card}
      className="panel whats-changed"
      aria-labelledby={titleId}
    >
      {/* One way to close it, Got it below; feedback lives in More → Help (polish 1.62). */}
      <div className="whats-changed-heading">
        <Sparkles size={18} aria-hidden />
        <h2 id={titleId}>{whatsChangedTitle}</h2>
      </div>
      {whatsChangedSections(scope, GuardianWhy !== null, earlier, previous).map(
        (section) => (
          <div key={section.heading}>
            <h3>{section.heading}</h3>
            <ul>
              {section.items.map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
          </div>
        ),
      )}
      <div className="whats-changed-actions">
        <Button variant="ghost" onClick={dismiss}>
          Got it
        </Button>
      </div>
    </section>
  );
}
