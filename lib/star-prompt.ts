// The one-time "Enjoying BloomGauge?" star card at the bottom of Overview (Andrew, Sep 30;
// reworded and moved to seven days of use, Oct 5). The Mac counts the days from the setup
// record it already keeps and keeps whether the card was clicked or dismissed (GET/POST
// /api/star-prompt, native/star_prompt.py), so the choice survives restarts and the Mac and
// phone views agree. This browser keeps a copy only as a fallback for a save that didn't reach
// the Mac. It waits its turn in line of the one-time cards (behind the anonymous usage data
// ask while that can still show): the Mac says when one has to wait (native/one_time_cards.py).

/** The card waits until BloomGauge has been in use on this Mac for this many whole days. */
export const STAR_USED_DAYS = 7;
export const starPromptText = {
  title: 'Enjoying BloomGauge?',
  body: "Hi, I'm Andrew, the developer. If BloomGauge has been useful this week, a star on GitHub helps me out a lot and helps other providers find it. Thanks!",
  star: 'Star on GitHub',
  notNow: 'Not now',
};
export const starPromptLocalKey = 'bloom-star-prompt-v1';

export type StarPromptAction = 'star' | 'dismiss';
export type StarPromptStatus = {
  schema: 1;
  available: boolean;
  setupComplete: boolean;
  /** Whole days BloomGauge has been in use since setup finished, capped at STAR_USED_DAYS. */
  daysUsed: number;
  /** A one-time card ahead of it in line (the anonymous usage data ask) is still open, or was
   * closed today. */
  waiting: boolean;
  closed: boolean;
};

export function validStarPromptStatus(v: unknown): v is StarPromptStatus {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (
    r.schema === 1 &&
    typeof r.available === 'boolean' &&
    typeof r.setupComplete === 'boolean' &&
    typeof r.waiting === 'boolean' &&
    typeof r.closed === 'boolean' &&
    Number.isInteger(r.daysUsed) &&
    (r.daysUsed as number) >= 0 &&
    (r.daysUsed as number) <= STAR_USED_DAYS
  );
}

/**
 * Show the card only when all of these hold: the Mac can keep the choice, setup is finished,
 * BloomGauge has been in use for 7 whole days, nobody closed it (here or on another device),
 * it isn't waiting its turn, the live readings say it is earning right now (so no not-earning
 * alarm is up), and no problem or setup card is on screen.
 */
export function shouldShowStarPrompt({
  status,
  closedHere,
  earning,
  otherCards,
  problemPrompt,
}: {
  /** null while loading, or when the Mac can't be reached or read. */
  status: StarPromptStatus | null;
  /** Clicked or dismissed in this browser, even if the Mac didn't get it yet. */
  closedHere: boolean;
  /** Fresh live readings: provider online, earnings confirmed and recent. */
  earning: boolean;
  /** Problem and setup cards on Overview right now (lib/overview-cards). */
  otherCards: number;
  /** The "report a problem" prompt is up. */
  problemPrompt: boolean;
}): boolean {
  return (
    !closedHere &&
    status !== null &&
    status.available &&
    status.setupComplete &&
    !status.closed &&
    !status.waiting &&
    status.daysUsed >= STAR_USED_DAYS &&
    earning &&
    otherCards === 0 &&
    !problemPrompt
  );
}

export type LocalStarChoice = { action: StarPromptAction; saved: boolean };

/** This browser's copy of the choice; `saved` once the Mac confirmed it. */
export function readLocalStarChoice(
  raw: string | null,
): LocalStarChoice | null {
  try {
    const value: unknown = JSON.parse(raw || 'null');
    if (!value || typeof value !== 'object' || Array.isArray(value))
      return null;
    const { action, saved } = value as Record<string, unknown>;
    return (action === 'star' || action === 'dismiss') &&
      typeof saved === 'boolean'
      ? { action, saved }
      : null;
  } catch {
    return null;
  }
}

export const writeLocalStarChoice = (choice: LocalStarChoice) =>
  JSON.stringify({ action: choice.action, saved: choice.saved });
