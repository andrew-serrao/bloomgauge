// "Refresh now", app-wide: pull to refresh on the phone and the status panel's
// Refresh now button. Every live poller subscribes while it runs (startChartPolling
// does this for its callers), so one request refetches every card on screen at once
// and resolves when each has answered. No page reload, no lost scroll position.

/** Resolves true when the refetch succeeded, false when it failed, and null when the
 * card left the screen before it answered (not counted). */
export type RefreshListener = () => Promise<boolean | null>;
export type RefreshOutcome = { total: number; ok: number; failed: number };
export type RefreshState = {
  running: boolean;
  /** Increments with every request, so a view can tell a new refresh from the last. */
  seq: number;
  startedAt: number;
  finishedAt: number;
  outcome: RefreshOutcome | null;
};

const listeners = new Set<RefreshListener>();
const watchers = new Set<() => void>();
let state: RefreshState = {
  running: false,
  seq: 0,
  startedAt: 0,
  finishedAt: 0,
  outcome: null,
};
let current: Promise<RefreshOutcome> | null = null;

function publish(next: RefreshState) {
  state = next;
  for (const watcher of watchers) watcher();
}

/** Register a poller. The returned function unsubscribes it. */
export function onRefreshRequest(listener: RefreshListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Counts refresh requests. A shared read from before the latest one is not reused. */
export const refreshGeneration = () => state.seq;

export const getRefreshState = () => state;
export function subscribeRefreshState(changed: () => void) {
  watchers.add(changed);
  return () => {
    watchers.delete(changed);
  };
}

/** Refetch everything that is polling now. A request while one runs joins it. A card
 * that has not answered after timeoutMs counts as failed (its own retry continues). */
export function requestRefresh({
  timeoutMs = 12000,
  now = Date.now,
}: { timeoutMs?: number; now?: () => number } = {}): Promise<RefreshOutcome> {
  if (current) return current;
  const startedAt = now();
  publish({ ...state, running: true, seq: state.seq + 1, startedAt });
  const answers = [...listeners].map((listener) => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    let answer: Promise<boolean | null>;
    try {
      answer = Promise.resolve(listener()).catch(() => false);
    } catch {
      answer = Promise.resolve(false);
    }
    return Promise.race([answer, late]).finally(() => clearTimeout(timer));
  });
  const run = Promise.all(answers).then((results) => {
    const counted = results.filter((r): r is boolean => r !== null);
    const outcome = {
      total: counted.length,
      ok: counted.filter(Boolean).length,
      failed: counted.filter((r) => !r).length,
    };
    current = null;
    publish({ ...state, running: false, finishedAt: now(), outcome });
    return outcome;
  });
  current = run;
  return run;
}

/** Tests only: forget listeners and state between cases. */
export function resetRefreshSignal() {
  listeners.clear();
  current = null;
  publish({
    running: false,
    seq: 0,
    startedAt: 0,
    finishedAt: 0,
    outcome: null,
  });
}
