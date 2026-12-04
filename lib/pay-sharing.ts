// Pay summaries (native/pay_sharing.py), part of "anonymous usage data" in the app (Andrew,
// Oct 3 11:48): a new install agrees on the setup screen, with the one consent line; an updated
// Mac is asked once, quietly (the anonymous usage data ask, components/dashboard/
// feature-counts.tsx). Here: their part of the one switch in More → Settings → Privacy
// (lib/usage-data.ts), and the Models screen's "built from N Macs" line (macsLikeThis). What is
// shared is only on the privacy page.

export const PAY_SHARING_PATH = '/api/pay-sharing';
export const PAY_SHARING_ACTION = 'pay-sharing';

export type PaySharingStatus = {
  schema: 2;
  /** False in a copy that keeps and sends nothing (the setup preview, a test build): no switch. */
  available: boolean;
  on: boolean;
  /** About how many Macs of this class at a time behind the starting estimates; 0: none. */
  macsLikeThis: number;
  /** Days of data behind them; 0 or absent (an older Mac): not stated. */
  daysLikeThis?: number;
};

export function readPaySharing(value: unknown): PaySharingStatus | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    v.schema !== 2 ||
    typeof v.available !== 'boolean' ||
    typeof v.on !== 'boolean' ||
    !Number.isInteger(v.macsLikeThis) ||
    (v.macsLikeThis as number) < 0 ||
    (v.daysLikeThis !== undefined &&
      (!Number.isInteger(v.daysLikeThis) || (v.daysLikeThis as number) < 0))
  )
    return null;
  return {
    schema: 2,
    available: v.available,
    on: v.available && v.on,
    macsLikeThis: v.macsLikeThis as number,
    ...(v.daysLikeThis !== undefined
      ? { daysLikeThis: v.daysLikeThis as number }
      : {}),
  };
}

export type PaySharingReply = {
  status: PaySharingStatus | null;
  /** The Mac's own words when it didn't change (the phone turning it on, a send still in
   * progress), else ''. */
  error: string;
};

type Fetch = typeof fetch;

/** Read the switch (no argument), or turn it on or off. Never throws. */
export async function requestPaySharing(
  on?: boolean,
  fetcher: Fetch = fetch,
): Promise<PaySharingReply> {
  try {
    const response = await fetcher(PAY_SHARING_PATH, {
      method: on === undefined ? 'GET' : 'POST',
      cache: 'no-store',
      signal: AbortSignal.timeout(40_000),
      ...(on === undefined
        ? {}
        : {
            headers: {
              'Content-Type': 'application/json',
              'X-Bloom-Action': PAY_SHARING_ACTION,
            },
            body: JSON.stringify({ enabled: on }),
          }),
    });
    const value: unknown = await response.json().catch(() => null);
    if (response.ok) return { status: readPaySharing(value), error: '' };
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

/** The Models screen's line. Only the counts shared-priors.json records: never a guess. Macs:
 * about how many had a model loaded at a time (v1, Oct 3); days: "over D days" when the file
 * states them, else left out. */
export function estimatesLine(macs: number, days = 0): string {
  if (!Number.isInteger(macs) || macs <= 0)
    return 'Estimates for Macs like yours: built from this Mac’s own history.';
  const over =
    Number.isInteger(days) && days > 0
      ? ` over ${days} day${days === 1 ? '' : 's'}`
      : '';
  return `Estimates for Macs like yours: built from about ${macs} Mac${macs === 1 ? '' : 's'} at a time${over}.`;
}
