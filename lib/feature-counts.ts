// Anonymous feature counts (native/feature_counts.py; work/feature-counts-2026-10-02/SPEC.md,
// Andrew, Oct 2 2026). The page counts which screens and key buttons get used, and how many
// clicks a few tasks take, by names from lib/feature-events.ts only. It keeps them in memory
// and hands them to the Mac's own local API about every 30 seconds (never one request per
// click); the Mac adds them to today's tally and sends the day before's once a day, with no ID.
// The phone counts the same, through the Mac. Nothing is counted until the Mac says so
// (`counting`): a new install's Agree on the setup screen, optional usage sharing on, or the
// switch in More → Settings → Privacy; an explicit off there always wins. In the app these are only
// "anonymous usage data", with a link to the privacy notice (Andrew, Oct 2 23:05).
import {
  featureScreens,
  isFeatureEvent,
  stepBucket,
  type FeatureEvent,
  type FeatureTask,
} from './feature-events';

export const FEATURE_COUNTS_ACTION = 'feature-counts';
export const FEATURE_COUNTS_PATH = '/api/feature-counts';
/** The privacy notice's section on it (the app opens this exact link: native/App.swift). */
export const FEATURE_COUNTS_PRIVACY_URL =
  'https://bloomgauge.io/privacy#feature-counts';
/** usage-sharing.tsx fires this after the usage-sharing choice changes: the page asks again. */
export const USAGE_CHOICE_EVENT = 'bloom-usage-choice-changed';
/** The most one name counts a day (the Mac caps again). */
export const FEATURE_CAP = 50;
export const FLUSH_MS = 30_000;
/** A task not done within 10 minutes counts as start only. */
export const TASK_TIMEOUT_MS = 10 * 60_000;
/** Back after this long away: the screen on show counts as a new visit. */
export const REVISIT_MS = 5 * 60_000;
/** How long Why not earning?'s explanation stays on screen before it counts as read. */
export const WHY_READ_MS = 5_000;

export const featureCountsCopy = {
  /** The one switch in More → Settings → Privacy, for feature counts and pay summaries alike
   * (Andrew, Oct 2 23:05 and Oct 3: "keep it simpler"; lib/usage-data.ts). */
  title: 'Share anonymous usage data',
  /** The switch's line: what it covers includes pay summaries (Andrew, Oct 7: on for anyone
   * who accepted anonymous usage data); while they are off by an earlier no, it says so. */
  includesPay: 'Includes pooled pay summaries.',
  payOff: 'Pooled pay summaries are off on this Mac.',
  more: 'Learn more',
  /** The quiet ask on an updated Mac, one of Overview's one-time cards (Andrew, Oct 2). One
   * ask covers anonymous usage data and pay summaries (native/pay_sharing.py) when neither has
   * an answer (Andrew, Oct 3 11:48). */
  ask: 'Help improve BloomGauge by sharing anonymous usage data?',
  /** The same ask when only pay summaries have no answer: someone whose switch already shows
   * on, or who already said No thanks to the line above, isn't asked that line twice. */
  askEstimates:
    'Help improve BloomGauge’s estimates by sharing anonymous usage data?',
  sure: 'Sure',
  noThanks: 'No thanks',
  /** After Sure, or the switch turned on: once, for a few seconds (Andrew, Oct 3). */
  thanks: 'Thank you, this really helps.',
} as const;

export type FeatureCountsView = {
  /** False in a collector that keeps nothing (the setup preview): no switch. */
  available: boolean;
  /** The switch: the person's own choice, else usage sharing's. */
  on: boolean;
  /** On: the page counts. */
  counting: boolean;
  /** The quiet ask shows (GET only: an updated Mac without a choice, its turn in line). */
  ask: boolean;
  /** What it asks about (GET only): these counts ('counts') and pay summaries ('pay'),
   * whichever has no answer yet. Empty when it doesn't show. */
  askFor: AskPart[];
};

export type AskPart = 'counts' | 'pay';

export function readFeatureCounts(value: unknown): FeatureCountsView | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.available !== 'boolean' ||
    typeof v.on !== 'boolean' ||
    typeof v.counting !== 'boolean'
  )
    return null;
  const on = v.available && v.on;
  const askFor = Array.isArray(v.askFor)
    ? (['counts', 'pay'] as const).filter((part) =>
        (v.askFor as unknown[]).includes(part),
      )
    : [];
  // Asked about feature counts only while they are off; pay summaries have their own switch.
  const ask =
    v.ask === true &&
    v.available &&
    askFor.length > 0 &&
    !(on && askFor.includes('counts'));
  return {
    available: v.available,
    on,
    counting: on && v.counting,
    ask,
    askFor: ask ? askFor : [],
  };
}

export type FeatureCountsBody =
  | { action: 'count'; counts: Partial<Record<FeatureEvent, number>> }
  | { action: 'set'; on: boolean }
  /** The quiet ask's Sure or No thanks, for what it showed (`for`, its askFor). */
  | { action: 'answer'; on: boolean; for: AskPart[] };

export type FeatureCountsReply = {
  view: FeatureCountsView | null;
  /** The phone may only turn it off. */
  macOnly: boolean;
};

type Fetch = typeof fetch;

/** One change or batch (best-effort: nothing waits on it, and a failure counts nothing). */
export async function sendFeatureCounts(
  body: FeatureCountsBody,
  signal: AbortSignal = AbortSignal.timeout(8000),
  options: { keepalive?: boolean; fetcher?: Fetch } = {},
): Promise<FeatureCountsReply> {
  try {
    const response = await (options.fetcher ?? fetch)(FEATURE_COUNTS_PATH, {
      method: 'POST',
      cache: 'no-store',
      signal,
      keepalive: options.keepalive,
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': FEATURE_COUNTS_ACTION,
      },
      body: JSON.stringify(body),
    });
    const value: unknown = await response.json().catch(() => null);
    return {
      view: response.ok ? readFeatureCounts(value) : null,
      macOnly:
        response.status === 403 &&
        !!value &&
        typeof value === 'object' &&
        (value as Record<string, unknown>).status === 'mac_only',
    };
  } catch {
    return { view: null, macOnly: false };
  }
}

export async function readFeatureCountsView(
  signal: AbortSignal,
  fetcher: Fetch = fetch,
): Promise<FeatureCountsView | null> {
  try {
    const response = await fetcher(FEATURE_COUNTS_PATH, {
      cache: 'no-store',
      signal,
    });
    return response.ok ? readFeatureCounts(await response.json()) : null;
  } catch {
    return null;
  }
}

// ---- The counter ------------------------------------------------------------------------

/** window.setTimeout's id, or whatever a test's clock hands back. */
export type Timer = number | object;
export type CounterOptions = {
  now: () => number;
  /** POST a batch; the Mac's view after it, or null when it didn't arrive. */
  post: (
    counts: Partial<Record<FeatureEvent, number>>,
    leaving: boolean,
  ) => Promise<FeatureCountsView | null>;
  /** GET the Mac's view (null: unknown). */
  read: () => Promise<FeatureCountsView | null>;
  setTimer: (run: () => void, ms: number) => Timer;
  clearTimer: (timer: Timer) => void;
};

export type FeatureCounter = ReturnType<typeof createFeatureCounter>;

/** The page's tally, separate from the browser so it can be tested. Counts wait in memory until
 * the Mac says counting is on; when it says off they are thrown away, and so are open tasks. */
export function createFeatureCounter(options: CounterOptions) {
  // null: not known yet. Counts made meanwhile wait, and go only if the answer is yes.
  let counting: boolean | null = null;
  let pending = new Map<FeatureEvent, number>();
  const tasks = new Map<FeatureTask, { at: number; steps: number }>();
  let timer: Timer | null = null;
  let flushing: Promise<void> | null = null;
  let reading: Promise<void> | null = null;
  let screen: FeatureEvent | null = null;
  let hiddenAt: number | null = null;

  function add(event: FeatureEvent, n = 1) {
    pending.set(event, Math.min(FEATURE_CAP, (pending.get(event) ?? 0) + n));
  }
  function schedule(ms = FLUSH_MS) {
    if (timer === null)
      timer = options.setTimer(() => {
        timer = null;
        void flush();
      }, ms);
  }
  function expire() {
    const now = options.now();
    for (const [task, open] of tasks)
      if (now - open.at > TASK_TIMEOUT_MS) tasks.delete(task); // start only
  }
  function count(event: FeatureEvent) {
    if (counting === false || !isFeatureEvent(event)) return;
    add(event);
    schedule();
  }
  function apply(view: FeatureCountsView | null) {
    if (!view) return;
    counting = view.counting;
    if (!counting) {
      pending = new Map();
      tasks.clear();
    } else if (pending.size) schedule();
  }
  function refresh(): Promise<void> {
    reading ??= options
      .read()
      .then(apply)
      .finally(() => {
        reading = null;
      });
    return reading;
  }
  async function send(leaving: boolean) {
    if (counting === null) await refresh();
    if (counting !== true || !pending.size) return;
    const batch = pending;
    pending = new Map();
    const view = await options.post(Object.fromEntries(batch), leaving);
    if (view) apply(view);
    else {
      // Didn't arrive (the Mac restarting, the phone offline): kept for the next try.
      for (const [event, n] of batch) add(event, n);
      if (counting === true) schedule(FLUSH_MS * 2);
    }
  }
  function flush(leaving = false): Promise<void> {
    if (timer !== null) {
      options.clearTimer(timer);
      timer = null;
    }
    flushing ??= send(leaving).finally(() => {
      flushing = null;
    });
    return flushing;
  }
  return {
    count,
    apply,
    refresh,
    flush,
    /** A screen became visible (once per visit). */
    screen(event: FeatureEvent) {
      screen = event;
      count(event);
    },
    /** The window was hidden or shown again: hidden sends what waits; back after a while, the
     * screen on show is a new visit. */
    visibility(hidden: boolean) {
      if (hidden) {
        hiddenAt = options.now();
        void flush(true);
        return;
      }
      const away = hiddenAt === null ? 0 : options.now() - hiddenAt;
      hiddenAt = null;
      if (screen && away >= REVISIT_MS) count(screen);
    },
    taskStart(task: FeatureTask) {
      expire();
      if (counting === false || tasks.has(task)) return; // one already open continues
      tasks.set(task, { at: options.now(), steps: 1 });
      count(`task.${task}.start`);
    },
    /** One click on a button, link or control: a step for every open task. */
    taskStep() {
      expire();
      for (const open of tasks.values()) open.steps++;
    },
    taskDone(task: FeatureTask) {
      expire();
      const open = tasks.get(task);
      if (!open) return;
      tasks.delete(task);
      count(`task.${task}.done`);
      count(`task.${task}.steps_${stepBucket(open.steps)}`);
    },
    /** For tests: what waits to be sent, and which tasks are open. */
    pending: () => Object.fromEntries(pending) as Record<string, number>,
    open: () => [...tasks.keys()],
    counting: () => counting,
  };
}

// ---- The page's one counter -------------------------------------------------------------

/** What a click must land on to count as a step: a button, link or control. A click on a
 * label is left to the control it forwards to, so a checkbox counts once. */
export const STEP_TARGETS =
  'button, a[href], input, select, textarea, summary, [role="button"], [role="switch"], [role="radio"], [role="checkbox"], [role="tab"], [role="option"], [role="menuitem"]';

export function isStep(target: unknown): boolean {
  return (
    !!target &&
    typeof (target as Element).closest === 'function' &&
    (target as Element).closest(STEP_TARGETS) !== null
  );
}

let page: FeatureCounter | null = null;

function pageCounter(): FeatureCounter | null {
  if (page) return page;
  if (typeof window === 'undefined' || typeof document === 'undefined')
    return null;
  const counter = createFeatureCounter({
    now: () => Date.now(),
    post: async (counts, leaving) =>
      (
        await sendFeatureCounts(
          { action: 'count', counts },
          AbortSignal.timeout(8000),
          { keepalive: leaving },
        )
      ).view,
    read: () => readFeatureCountsView(AbortSignal.timeout(8000)),
    setTimer: (run, ms) => window.setTimeout(run, ms),
    clearTimer: (t) => window.clearTimeout(t as number),
  });
  page = counter;
  // Capture: the step is counted before the click's own handler can finish a task.
  document.addEventListener(
    'click',
    (event) => {
      if (event.isTrusted && isStep(event.target)) counter.taskStep();
    },
    true,
  );
  document.addEventListener('visibilitychange', () =>
    counter.visibility(document.hidden),
  );
  window.addEventListener('pagehide', () => void counter.flush(true));
  // Usage sharing turned on or off here: ask the Mac at once. Elsewhere (the switch on the
  // phone, the Mac's window for the phone): within 10 minutes, or at the next batch, which the
  // Mac drops while it is off.
  window.addEventListener(USAGE_CHOICE_EVENT, () => void counter.refresh());
  window.setInterval(() => void counter.refresh(), 10 * 60_000);
  void counter.refresh();
  return counter;
}

/** Count one key button. */
export function countFeature(event: FeatureEvent) {
  pageCounter()?.count(event);
}

/** A screen became visible (app-navigation.tsx). Opening Why not earning? starts its task. */
export function countScreen(id: string) {
  const event = (featureScreens as Record<string, FeatureEvent>)[id];
  const counter = pageCounter();
  if (!counter || !event) return;
  counter.screen(event);
  if (id === 'why') counter.taskStart('why_not_earning');
}

export function startFeatureTask(task: FeatureTask) {
  pageCounter()?.taskStart(task);
}

export function finishFeatureTask(task: FeatureTask) {
  pageCounter()?.taskDone(task);
}

/** The Mac's view, from any reply that carries it (the switch). */
export function applyFeatureCountsView(view: FeatureCountsView | null) {
  pageCounter()?.apply(view);
}
