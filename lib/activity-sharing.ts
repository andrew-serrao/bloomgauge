// Detailed usage data (native/activity_sharing.py; Andrew, Oct 27): this Mac's event log and an
// hourly summary of its work and pay, with its chip and memory, about once an hour. On by
// default for everyone (Andrew, Oct 28): a new install's setup screen says so; an updated Mac is
// told once on Overview (components/dashboard/activity-sharing.tsx); one that said no to another
// kind of sharing before sends nothing until that notice has shown. Pseudonymous, never "anonymous": every line here
// says so. What is sent is on the privacy page (activityPrivacyUrl).

import { readNetworkCounts, type NetworkCounts } from './network-counts';
export const ACTIVITY_SHARING_PATH = '/api/activity-sharing';
export const ACTIVITY_SHARING_ACTION = 'activity-sharing';
export const activityPrivacyUrl = 'https://bloomgauge.io/privacy#detailed-usage-data';

/** The words, in one place (lib/privacy.ts's row quotes the title and line). */
export const activityCopy = {
  title: 'Share detailed usage data',
  line: 'A log of what BloomGauge does on this Mac, an hourly summary of its work and pay, and how its Switch and Stay calls turned out, with its chip and memory. Turning it on also sends the last 7 days of hourly summaries. Pseudonymous: a random ID, never your name or Darkbloom account.',
  /** Settings' switch (Andrew, Oct 30 pass): the same facts, shorter. The privacy page and
   * lib/privacy.ts keep the full line. */
  short:
    'Its activity log, hourly work and pay, and how its Switch and Stay calls turned out, with chip and memory; on turning on, the 7 days before too. Pseudonymous: a random ID, never your name or account.',
  noticeTitle: 'Detailed usage data is now on.',
  changedTitle: 'Something changed: detailed usage data is now on.',
  notice:
    'Your Mac’s real pay hours help set the pay figure other Macs like yours use, and BloomGauge gets more accurate as more Macs share.',
  changedTail: ' Nothing was sent before this notice.',
  newTail: ' It includes this Mac’s hourly summaries from the 7 days before.',
  noticePrivacy: 'Pseudonymous: a random ID, never your name or account. Turn it off any time:',
  gotIt: 'Got it',
  turnOff: 'Turn off',
  offNote: 'Detailed usage data is off. Anything sent is being deleted.',
  whatsSent: 'What’s sent',
  test: 'This test build marks what it sends as a test.',
} as const;

export type ActivitySharingStatus = {
  schema: 1;
  /** False in a copy that keeps and sends nothing (the setup preview): no switch, no card. */
  available: boolean;
  on: boolean;
  /** The Overview notice may show now (on by default, not yet seen, its turn; never on the phone). */
  ask: boolean;
  /** The notice's words: 'changed' for a Mac that said no to another kind of sharing before. */
  noticeKind: 'new' | 'changed';
  /** It sends the week before it was turned on (from 1.65.2; never after an earlier no). */
  past: boolean;
  lastSentAt: number | null;
  test: boolean;
  /** What this Mac's shared data feeds (lib/network-counts.ts); null until the pay file has counts. */
  network: NetworkCounts | null;
};

export function readActivitySharing(value: unknown): ActivitySharingStatus | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    v.schema !== 1 ||
    typeof v.available !== 'boolean' ||
    typeof v.on !== 'boolean' ||
    typeof v.ask !== 'boolean' ||
    typeof v.test !== 'boolean' ||
    (v.lastSentAt !== null && typeof v.lastSentAt !== 'number')
  )
    return null;
  return {
    schema: 1,
    available: v.available,
    on: v.available && v.on,
    ask: v.available && v.ask,
    noticeKind: v.noticeKind === 'changed' ? 'changed' : 'new',
    past: v.past === true,
    lastSentAt: v.lastSentAt as number | null,
    test: v.test,
    network: readNetworkCounts(v.network),
  };
}

export type ActivitySharingReply = {
  status: ActivitySharingStatus | null;
  /** The Mac's own words when it didn't change (the phone turning it on), else ''. */
  error: string;
};

type Fetch = typeof fetch;

/** Read (no change), set the switch ({enabled}), or say the notice was on screen ({notice}). Never
 * throws. */
export async function requestActivitySharing(
  change?: { enabled: boolean } | { notice: true },
  fetcher: Fetch = fetch,
): Promise<ActivitySharingReply> {
  try {
    const response = await fetcher(ACTIVITY_SHARING_PATH, {
      method: change === undefined ? 'GET' : 'POST',
      cache: 'no-store',
      signal: AbortSignal.timeout(20_000),
      ...(change === undefined
        ? {}
        : {
            headers: {
              'Content-Type': 'application/json',
              'X-Bloom-Action': ACTIVITY_SHARING_ACTION,
            },
            body: JSON.stringify(change),
          }),
    });
    const value: unknown = await response.json().catch(() => null);
    if (response.ok) return { status: readActivitySharing(value), error: '' };
    const message =
      value &&
      typeof value === 'object' &&
      typeof (value as Record<string, unknown>).error === 'string'
        ? ((value as Record<string, unknown>).error as string)
        : '';
    return { status: null, error: message };
  } catch {
    return { status: null, error: '' };
  }
}
