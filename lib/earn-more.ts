// The one-time "Earn more on this Mac?" card on Overview (native/earn_more_card.py), for an
// existing provider whose setup (flow A, lib/setup-flow.ts) left the Manager and Keep my
// model loaded off. After the first earning day, once: Turn on (both, through setup's own
// paths, after confirming the restart) or Not now. The Mac keeps the choice; it is first in
// line of the one-time cards (native/one_time_cards.py).

export const EARN_MORE_EARNING_DAYS = 1;
export const earnMoreCopy = {
  title: 'Earn more on this Mac?',
  body: 'BloomGauge can keep the best-paying model loaded and restart Darkbloom if it stops.',
  turnOn: 'Turn on',
  notNow: 'Not now',
  /** The confirmation before Turn on reaches the Mac. */
  confirm:
    'Darkbloom may restart to load the best-paying model. Turn on the Manager and Keep my model loaded?',
  yes: 'Yes, turn on',
  cancel: 'Cancel',
} as const;

export type EarnMoreAction = 'turn-on' | 'dismiss';
export type EarnMoreStatus = {
  schema: 1;
  available: boolean;
  /** Separate days this Mac earned since setup, capped at EARN_MORE_EARNING_DAYS. */
  earningDays: number;
  /** A one-time card ahead of it in line is still open, or was closed today. */
  waiting: boolean;
  closed: boolean;
};

export function validEarnMoreStatus(v: unknown): v is EarnMoreStatus {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (
    r.schema === 1 &&
    typeof r.available === 'boolean' &&
    typeof r.waiting === 'boolean' &&
    typeof r.closed === 'boolean' &&
    Number.isInteger(r.earningDays) &&
    (r.earningDays as number) >= 0 &&
    (r.earningDays as number) <= EARN_MORE_EARNING_DAYS
  );
}

/** Show the card only when the Mac can keep the choice, this Mac has earned on a day since
 * setup, nobody closed it, it isn't waiting its turn, and no attention card is on screen. */
export function shouldShowEarnMore({
  status,
  otherCards,
}: {
  status: EarnMoreStatus | null;
  otherCards: number;
}): boolean {
  return (
    status !== null &&
    status.available &&
    !status.closed &&
    !status.waiting &&
    status.earningDays >= EARN_MORE_EARNING_DAYS &&
    otherCards === 0
  );
}
