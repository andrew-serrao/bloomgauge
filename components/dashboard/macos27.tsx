'use client';
// macOS 27 and base rewards (Darkbloom 0.9.18; lib/macos27.ts, work/onboarding-2026-09-30/
// MACOS27.md). Flow A's line and Overview's weekly card, shown only with BASE_REWARD_NOTICE_27
// on and BK Guardian's verdict.outside saying base rewards are missing because of macOS
// ('base-macos27'). With the switch off nothing here reads anything.
import { useEffect, useState } from 'react';
import {
  BASE_REWARD_NOTICE_27,
  baseNoticeKind,
  baseOutsideFromHealth,
  card,
  CARD_DISMISSED_KEY,
  cardDue,
  existingSetupLine,
  majorOf,
  readDismissedAt,
  type BaseOutside,
} from '@/lib/macos27';
import { useOverviewCard } from '@/lib/overview-cards';
import { setupBridge } from '@/lib/setup-bridge';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { SoftwareUpdate } from './software-update';

const HEALTH = '/api/guardian/health';
const SHARED_MS = 20000; // as Why not earning? (guardian-why.tsx): one request serves both
const POLL_MS = 60000;

/** guardian-why.tsx readOptional's shape, so a shared reply suits both readers. */
async function readOptional(response: Response) {
  if (response.status === 404) return { missing: true, value: null };
  if (!response.ok) throw new Error(`Unavailable (HTTP ${response.status}).`);
  return { missing: false, value: (await response.json()) as unknown };
}

/** GET /api/guardian/health's reply, whichever reader filled the shared request. */
function healthOf(reply: unknown): unknown {
  return reply && typeof reply === 'object' && 'missing' in reply
    ? (reply as { value?: unknown }).value
    : reply;
}

/** BK Guardian's base-reward cause (verdict.outside), read every minute while `active` and the
 * page is visible. With the switch off: null, and no request at all. A failed read keeps the
 * last reading; a build without Guardian (404) has none. */
export function useBaseOutside(
  active: boolean,
  enabled = BASE_REWARD_NOTICE_27,
): BaseOutside | null {
  const visible = usePageVisible();
  const [outside, setOutside] = useState<BaseOutside | null>(null);
  useEffect(() => {
    if (!enabled || !active || !visible) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      try {
        const reply = await sharedGet(
          HEALTH,
          SHARED_MS,
          control.signal,
          readOptional,
        );
        if (!control.signal.aborted)
          setOutside(baseOutsideFromHealth(healthOf(reply)));
      } catch {
        /* Kept: tried again next minute. */
      }
      if (!control.signal.aborted) timer = setTimeout(read, POLL_MS);
    };
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [enabled, active, visible]);
  return enabled ? outside : null;
}

/** Software Update opens here: the Mac app, or a browser on the Mac itself (not the phone). */
function onThisMac(): boolean {
  if (setupBridge()) return true;
  try {
    return ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(
      window.location.hostname,
    );
  } catch {
    return false;
  }
}

/** Flow A (Darkbloom already on this Mac), under its status line: one line and Open Software
 * Update, while Guardian says base rewards are missing because of macOS. */
export function BaseRewardSetupLine({
  active,
  macOS,
}: {
  active: boolean;
  /** GET /api/setup's macOS: a reading of 27 or later contradicts Guardian, so nothing shows. */
  macOS?: string | null;
}) {
  const outside = useBaseOutside(active);
  if (baseNoticeKind(outside, { localMajor: majorOf(macOS) }) !== 'macos27')
    return null;
  return (
    // <output> holds phrasing content only; this live region holds a block and a button.
    // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role
    <div className="setup-base-reward" role="status">
      <p>{existingSetupLine}</p>
      <SoftwareUpdate lead={false} />
    </div>
  );
}

/** Overview: "Update to macOS 27 to get base rewards again." Once a week until the Mac is
 * updated (Guardian stops saying 'base-macos27' then); "Not now" hides it for a week in this
 * browser. Never for 'base-app-attest' (the status line carries Guardian's own words). */
export function MacOS27Card({ active }: { active: boolean }) {
  const outside = useBaseOutside(active);
  const [dismissedAt, setDismissedAt] = useState<number | null>(() => {
    try {
      return readDismissedAt(localStorage.getItem(CARD_DISMISSED_KEY));
    } catch {
      return null;
    }
  });
  // This device's clock, read hourly: "Not now" lasts a week, so an hour is close enough.
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 3600 * 1000);
    return () => clearInterval(timer);
  }, []);
  const shown =
    active &&
    baseNoticeKind(outside) === 'macos27' &&
    cardDue(dismissedAt, now);
  useOverviewCard('macos27-base-reward', shown);
  if (!shown) return null;
  const notNow = () => {
    const at = Math.floor(Date.now() / 1000);
    setDismissedAt(at);
    setNow(at);
    try {
      localStorage.setItem(CARD_DISMISSED_KEY, String(at));
    } catch {
      /* Hidden until the page reloads. */
    }
  };
  return (
    <section className="macos27-card" aria-labelledby="macos27-card-title">
      <strong id="macos27-card-title">{card.title}</strong>
      <p>{card.body}</p>
      <div className="macos27-card-actions">
        {onThisMac() ? (
          <SoftwareUpdate tone="card" />
        ) : (
          <p className="footnote">{card.remote}</p>
        )}
        <button type="button" className="text-link" onClick={notNow}>
          {card.later}
        </button>
      </div>
    </section>
  );
}
