'use client';
import { useEffect, useState, type ReactNode } from 'react';
import { useAppNavigation } from './app-navigation';
import {
  NUDGE_REVEAL_EVENT,
  nudgeRevealWanted,
} from './nudge-key';
import { NUDGE_KEY_SECTION } from '@/lib/nudge-key';

/** Cards inside More that other screens link to (`now#notifications`, `now#nudge-key`):
 * More opens for them, so the card they open is on screen. */
const OPENS_FOR: readonly string[] = ['notifications', NUDGE_KEY_SECTION];

/** Control › Now (1.61): what you rarely need, under one closed row so the screen is the
 * status, the mode and This Mac. Opens itself for a link to a card inside it. */
export function MoreSection({ children }: { children: ReactNode }) {
  const { section } = useAppNavigation();
  const asked = section && OPENS_FOR.includes(section.id) ? section.nonce : 0;
  const [open, setOpen] = useState(() => nudgeRevealWanted() || asked > 0);
  // Each new request for a card in here opens it (adjusted while rendering, no effect).
  const [handled, setHandled] = useState(asked);
  if (asked !== handled) {
    setHandled(asked);
    if (asked > 0) setOpen(true);
  }
  useEffect(() => {
    const reveal = () => setOpen(true);
    window.addEventListener(NUDGE_REVEAL_EVENT, reveal);
    return () => window.removeEventListener(NUDGE_REVEAL_EVENT, reveal);
  }, []);
  return (
    <details
      className="quiet-disclosure more-section"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>More</summary>
      <div className="more-section-body">{children}</div>
    </details>
  );
}
