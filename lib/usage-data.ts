// The one "Share anonymous usage data" switch in More → Settings → Privacy (Andrew, Oct 3: "keep
// it simpler"). It covers both parts of anonymous usage data, whose states the Mac keeps
// separately: feature counts (lib/feature-counts.ts, native/feature_counts.py) and pay
// summaries (lib/pay-sharing.ts, native/pay_sharing.py).
// - It shows on while either part is on. On the Mac, pay summaries without a choice of their
//   own follow feature counts (Andrew, Oct 7). A Mac that declined pay summaries before keeps
//   that part off while its feature counts are on, until the person turns the switch off and
//   on; the switch's line then says so (`payOff`), else that it includes them.
// - On turns both on; off turns both off. Off always goes through on the Mac, offline too:
//   pay summaries first (the Mac stops sending at once and deletes the website's copy when the
//   website answers), then feature counts, even if the first part couldn't be changed. The
//   phone may turn it off, never on.
// Plus the thank-you after a yes (Andrew, Oct 3: "you can add a thank you once they accept"),
// shown once in this browser.
import {
  readFeatureCountsView,
  sendFeatureCounts,
  type FeatureCountsView,
} from './feature-counts';
import { requestPaySharing, type PaySharingStatus } from './pay-sharing';

export type UsageDataSwitch = {
  /** Either part can be changed here (neither in the setup preview or a test build). */
  available: boolean;
  /** Either part is on. */
  on: boolean;
  /** On, but pay summaries are off on this Mac (it said no to them before). */
  payOff: boolean;
  counts: FeatureCountsView | null;
  pay: PaySharingStatus | null;
};

export function usageDataSwitch(
  counts: FeatureCountsView | null,
  pay: PaySharingStatus | null,
): UsageDataSwitch {
  const countsOn = !!counts?.available && counts.on;
  const payOn = !!pay?.available && pay.on;
  return {
    available: !!counts?.available || !!pay?.available,
    on: countsOn || payOn,
    payOff: countsOn && !!pay?.available && !payOn,
    counts,
    pay,
  };
}

type Fetch = typeof fetch;

/** The switch as the Mac has it now. Null parts: that part couldn't be read. */
export async function readUsageData(
  signal: AbortSignal,
  fetcher: Fetch = fetch,
): Promise<UsageDataSwitch> {
  const [counts, pay] = await Promise.all([
    readFeatureCountsView(signal, fetcher),
    requestPaySharing(undefined, fetcher).then(({ status }) => status),
  ]);
  return usageDataSwitch(counts, pay);
}

export const MAC_ONLY = 'Turn this on in BloomGauge on your Mac.';
export const SAVE_FAILED = 'Could not save. Try again.';

/**
 * Turn both parts on or off, from `current`. Returns the switch after what changed and, when
 * something didn't, the reason. Off: pay summaries, then feature counts whatever the first
 * reply was (off must never leave one part on because the other failed). On: feature counts
 * first (the phone is refused there), then pay summaries.
 */
export async function setUsageData(
  on: boolean,
  current: UsageDataSwitch,
  fetcher: Fetch = fetch,
): Promise<{ value: UsageDataSwitch; error: string }> {
  let { counts, pay } = current;
  const changeCounts = async () => {
    if (!counts?.available) return '';
    const reply = await sendFeatureCounts(
      { action: 'set', on },
      AbortSignal.timeout(8000),
      { fetcher },
    );
    if (reply.view) counts = reply.view;
    return reply.view ? '' : reply.macOnly ? MAC_ONLY : SAVE_FAILED;
  };
  const changePay = async () => {
    if (!pay?.available) return '';
    const reply = await requestPaySharing(on, fetcher);
    if (reply.status) pay = reply.status;
    return reply.status ? '' : reply.error || SAVE_FAILED;
  };
  let error: string;
  if (on) error = (await changeCounts()) || (await changePay());
  else {
    const payError = await changePay();
    const countsError = await changeCounts();
    error = payError || countsError;
  }
  return { value: usageDataSwitch(counts, pay), error };
}

// ---- The thank-you after a yes ------------------------------------------------------------

export const THANKS_KEY = 'bloom-usage-thanks-v1';
/** How long the thank-you stays before it hides. */
export const THANKS_MS = 4_000;

type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem'>;

function storage(): Storage | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

let thankedThisLoad = false;

/**
 * The thank-you may show now: it never showed in this browser before. Claims it, so it won't
 * show again after this (storage blocked: not again in this page load).
 */
export function claimThanks(store: Storage | null = storage()): boolean {
  if (thankedThisLoad) return false;
  try {
    if (store?.getItem(THANKS_KEY)) return false;
    store?.setItem(THANKS_KEY, '1');
  } catch {
    /* blocked: once per page load */
  }
  thankedThisLoad = true;
  return true;
}
