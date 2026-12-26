// More › This Mac › Sandbox (native/sandbox_control.py, GET/POST /api/sandbox): the Darkbloom
// Sandbox add-on's status, Pause and Resume, jobs at a time, and Repair. The owner's phone can
// view, pause and resume; the rest runs Darkbloom's installer and is for the Mac window only.
// Nothing renders when the add-on's folder is absent.
import { ageText } from './age-text';
import { bytesText } from './disk-writes';

export const SANDBOX_PATH = '/api/sandbox';
export const SANDBOX_ACTION = 'sandbox';
export const SANDBOX_TITLE = 'Sandbox';
export const SANDBOX_INFO =
  'Darkbloom’s Sandbox runs paid jobs in virtual machines on this Mac. Job writes count in This Mac’s total on Disk writes, not in Darkbloom’s.';
export const PHONE_TEXT = 'Change this on the Mac.';
export const PAUSE_CONFIRM =
  'Running jobs finish. No new jobs start until you resume.';
export const SLOTS_CONFIRM =
  'Darkbloom’s installer runs again and may update the Sandbox.';
export const REPAIR_CONFIRM = SLOTS_CONFIRM;
export const INFERENCE_HELD_TEXT =
  'Darkbloom isn’t serving models while a Sandbox job runs.';
export const AUTO_LABEL = 'Repair the Sandbox when a slot is stuck';
export const AUTO_LINE =
  'Off unless you turn it on. After 5 minutes with more slots taken than jobs running, BloomGauge runs the installer again. If two tries don’t free the slot, it stops and sends one notice.';
export const UNCONFIRMED =
  'Not confirmed. Check the Sandbox before trying again.';
export const INTERRUPTED = 'Interrupted · checking…';
export const LINUX_MAX = 16;
export const MACOS_MAX = 2;
export const RANGE_TEXT =
  'Choose 0 to 16 Linux jobs and 0 to 2 macOS jobs at a time, not both 0.';
export const SAME_TEXT = 'These are the jobs at a time already set.';

export type Platform = 'linux' | 'macos';
export const PLATFORMS: readonly Platform[] = ['linux', 'macos'];
const PLATFORM_NAME: Record<Platform, string> = {
  linux: 'Linux',
  macos: 'macOS',
};

export type SandboxSlot = { total: number; free: number | null };
export type SandboxImage = {
  platform: Platform;
  state: string | null;
  progress: number | null;
};
export type SandboxResult = {
  id: string;
  kind: 'pause' | 'resume' | 'slots' | 'repair' | 'auto';
  status: 'working' | 'done' | 'failed' | 'unknown';
  detail: string;
  at: number;
};
export type SandboxPay = {
  weekMicroUsd: number;
  rows: { at: number; microUsd: number; allMacs: boolean }[];
};
export type SandboxView = {
  available: boolean;
  /** Why there is no card or reading: 'absent' (no add-on folder), 'unreadable', 'unavailable'. */
  reason: string | null;
  state: string | null;
  known: boolean;
  detail: string | null;
  slots: Record<Platform, SandboxSlot> | null;
  totals: Record<Platform, number> | null;
  jobsRunning: number | null;
  accepting: boolean | null;
  images: SandboxImage[];
  workspaces: number | null;
  cache: { usedBytes: number; maxBytes: number } | null;
  readAt: number | null;
  stale: boolean;
  checking: boolean;
  blocker: string | null;
  canPause: boolean;
  canResume: boolean;
  canSlots: boolean;
  canRepair: boolean;
  /** Why Repair is offered but can't be pressed, in words. */
  repairBlocker: string | null;
  stuck: boolean;
  autoRepair: boolean;
  canAuto: boolean;
  pay: SandboxPay | null;
  inferenceHeld: boolean | null;
  result: SandboxResult | null;
  lastRequestId: string | null;
  remote: boolean;
  at: number;
};
export type SandboxRequest =
  | { action: 'pause' | 'resume' | 'repair'; requestId: string }
  | {
      action: 'slots';
      requestId: string;
      linux: number;
      macos: number;
      expected: Record<Platform, number>;
    }
  | { action: 'auto'; requestId: string; on: boolean };

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const whole = (v: unknown, max = 1e9): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= max;
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown, limit: number): v is string =>
  typeof v === 'string' && v.length <= limit;
const orNull = <T>(v: unknown, ok: (x: unknown) => x is T): v is T | null =>
  v === null || ok(v);
const KINDS: readonly unknown[] = [
  'pause',
  'resume',
  'slots',
  'repair',
  'auto',
];
const STATUSES: readonly unknown[] = ['working', 'done', 'failed', 'unknown'];

function validSlots(v: unknown): v is Record<Platform, SandboxSlot> {
  return (
    record(v) &&
    PLATFORMS.every((p) => {
      const s = v[p];
      return (
        record(s) &&
        whole(s.total, 1024) &&
        (s.free === null || (whole(s.free, 1024) && s.free <= s.total))
      );
    })
  );
}
function validTotals(v: unknown): v is Record<Platform, number> {
  return record(v) && PLATFORMS.every((p) => whole(v[p], 1024));
}
function validImage(v: unknown): v is SandboxImage {
  return (
    record(v) &&
    (v.platform === 'linux' || v.platform === 'macos') &&
    orNull(v.state, (x): x is string => text(x, 40)) &&
    (v.progress === null ||
      (finite(v.progress) && v.progress >= 0 && v.progress <= 100))
  );
}
function validResult(v: unknown): v is SandboxResult {
  return (
    record(v) &&
    text(v.id, 64) &&
    KINDS.includes(v.kind) &&
    STATUSES.includes(v.status) &&
    text(v.detail, 500) &&
    finite(v.at)
  );
}
function validPay(v: unknown): v is SandboxPay {
  return (
    record(v) &&
    whole(v.weekMicroUsd, 1e15) &&
    Array.isArray(v.rows) &&
    v.rows.length <= 5 &&
    v.rows.every(
      (r) =>
        record(r) &&
        finite(r.at) &&
        whole(r.microUsd, 1e15) &&
        typeof r.allMacs === 'boolean',
    )
  );
}

/** The view from GET/POST /api/sandbox, or null when the reply doesn't fit. */
export function readSandbox(value: unknown): SandboxView | null {
  if (!record(value)) return null;
  const v = value;
  const ok =
    typeof v.available === 'boolean' &&
    orNull(v.reason, (x): x is string => text(x, 40)) &&
    orNull(v.state, (x): x is string => text(x, 40)) &&
    typeof v.known === 'boolean' &&
    orNull(v.detail, (x): x is string => text(x, 200)) &&
    (v.slots === null || validSlots(v.slots)) &&
    (v.totals === null || validTotals(v.totals)) &&
    (v.jobsRunning === null || whole(v.jobsRunning, 1024)) &&
    (v.accepting === null || typeof v.accepting === 'boolean') &&
    Array.isArray(v.images) &&
    v.images.length <= 8 &&
    v.images.every(validImage) &&
    (v.workspaces === null || whole(v.workspaces, 1024)) &&
    (v.cache === null ||
      (record(v.cache) &&
        whole(v.cache.usedBytes, 1e15) &&
        whole(v.cache.maxBytes, 1e15) &&
        v.cache.maxBytes > 0 &&
        v.cache.usedBytes <= v.cache.maxBytes)) &&
    (v.readAt === null || finite(v.readAt)) &&
    typeof v.stale === 'boolean' &&
    typeof v.checking === 'boolean' &&
    orNull(v.blocker, (x): x is string => text(x, 400)) &&
    typeof v.canPause === 'boolean' &&
    typeof v.canResume === 'boolean' &&
    typeof v.canSlots === 'boolean' &&
    typeof v.canRepair === 'boolean' &&
    orNull(v.repairBlocker, (x): x is string => text(x, 400)) &&
    typeof v.stuck === 'boolean' &&
    typeof v.autoRepair === 'boolean' &&
    typeof v.canAuto === 'boolean' &&
    (v.pay === null || validPay(v.pay)) &&
    (v.inferenceHeld === null || typeof v.inferenceHeld === 'boolean') &&
    (v.result === null || validResult(v.result)) &&
    orNull(v.lastRequestId, (x): x is string => text(x, 64)) &&
    typeof v.remote === 'boolean' &&
    finite(v.at);
  return ok ? (value as unknown as SandboxView) : null;
}

/** The card is there: the add-on's folder exists (the answer says so, read or not). */
export const showSandbox = (v: SandboxView | null): v is SandboxView =>
  !!v && v.available;

/** The card has controls: not for an old or unknown reading, nor for an add-on that isn't set
 * up or approved yet, where no command can be sent. */
export const sandboxControls = (v: SandboxView): boolean =>
  v.state !== null &&
  !v.stale &&
  v.known &&
  ![
    'not_installed',
    'waiting_for_approval',
    'waitlisted',
    'enrolling',
  ].includes(v.state);

/** A command is running (or was, when BloomGauge closed): controls wait. */
export const sandboxBusy = (v: SandboxView | null): boolean =>
  !!v && (v.checking || v.result?.status === 'working');

/** Readings over 10 minutes old are shown with their age and no controls. */
export const readingText = (v: SandboxView, now?: number): string | null =>
  v.stale && v.readAt !== null ? `Last read ${ageText(v.readAt, now)}` : null;

/** The state line: "Ready for jobs", "Running 1 job", "Paused: 1 job finishing", "Stopped", or the
 * state's own text (with Darkbloom's `detail`). */
export function stateText(v: SandboxView): string {
  if (!v.state)
    return v.reason === 'unreadable'
      ? 'Not readable right now'
      : 'Not available';
  const jobs = v.jobsRunning;
  const count = jobs === 1 ? '1 job' : jobs ? `${jobs} jobs` : null;
  const detail = v.detail ? `: ${v.detail}` : '';
  switch (v.state) {
    case 'ready':
      if (count) return `Running ${count}`;
      return v.accepting === false
        ? `Not taking jobs right now${detail}`
        : 'Ready for jobs';
    case 'running':
      return `Running ${count ?? 'jobs'}`;
    case 'paused':
      return count
        ? `Paused: ${count} finishing, no new jobs`
        : 'Paused: no new jobs';
    case 'stopped':
      return 'Stopped';
    case 'error':
      return `Error${detail}`;
    case 'downloading_images':
      return 'Getting ready: downloading images';
    case 'updating':
      return 'Updating';
    case 'not_installed':
      return 'Not set up on this Mac';
    case 'waiting_for_approval':
    case 'waitlisted':
    case 'enrolling':
      return 'Waiting for approval';
    default:
      return `${v.state.replace(/_/g, ' ')}${detail}`;
  }
}

/** The state line is amber: stopped, error, or a stuck slot. */
export const stateWarn = (v: SandboxView): boolean =>
  v.stuck || v.state === 'stopped' || v.state === 'error';

/** "macOS 1 of 2 in use", "Linux 0 of 3 in use". A platform with no slots, or none reported,
 * is left out. While paused, Darkbloom reports every slot as taken: no lines then. */
export function slotLines(v: SandboxView): string[] {
  if (!v.slots || v.accepting === false) return [];
  return (['macos', 'linux'] as const).flatMap((p) => {
    const s = v.slots?.[p];
    if (!s || s.total <= 0 || s.free === null) return [];
    return [`${PLATFORM_NAME[p]} ${s.total - s.free} of ${s.total} in use`];
  });
}

/** "Downloading the macOS image, 40%". */
export function imageLines(v: SandboxView): string[] {
  return (
    v.images
      // The image state's words aren't documented: a state naming a download in progress (not
      // "downloaded" or "not_downloaded"), or any unfinished percentage while the Sandbox itself
      // is downloading images.
      .filter(
        (i) =>
          (i.progress !== 100 &&
            /^(downloading|pulling|fetching)(\b|_)/i.test(i.state ?? '')) ||
          (v.state === 'downloading_images' &&
            i.progress !== null &&
            i.progress < 100),
      )
      .map((i) =>
        i.progress === null
          ? `Downloading the ${PLATFORM_NAME[i.platform]} image`
          : `Downloading the ${PLATFORM_NAME[i.platform]} image, ${Math.round(i.progress)}%`,
      )
  );
}

/** The VM cache as a meter: "VM cache 60 GB of 100 GB". */
export function cacheMeter(
  v: SandboxView,
): { text: string; share: number } | null {
  if (!v.cache) return null;
  return {
    text: `${bytesText(v.cache.usedBytes)} of ${bytesText(v.cache.maxBytes)}`,
    share: v.cache.usedBytes / v.cache.maxBytes,
  };
}
export const CACHE_LABEL = 'VM cache';

const dollars = (micro: number) => {
  const n = micro / 1e6;
  return n === 0 || n >= 0.1
    ? `$${n.toFixed(2)}`
    : `$${Number(n.toPrecision(2))}`;
};
/** "$1.20 in the last 7 days", or null with no pay. */
export const weekPayText = (v: SandboxView): string | null =>
  v.pay ? `${dollars(v.pay.weekMicroUsd)} in the last 7 days` : null;
/** Up to 5 latest paid rows: time, amount, and "all your Macs" where no Mac was named. */
export function payRows(
  v: SandboxView,
  zone?: string,
): { key: string; when: string; amount: string; where: string | null }[] {
  return (v.pay?.rows ?? []).slice(0, 5).map((r, i) => ({
    key: `${r.at}-${i}`,
    when: new Date(r.at * 1000).toLocaleString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: '2-digit',
      timeZone: zone,
    }),
    amount: dollars(r.microUsd),
    where: r.allMacs ? 'all your Macs' : null,
  }));
}

/** Repair is offered when the Sandbox is stopped, in error, or a slot is stuck. */
export const repairShown = (v: SandboxView): boolean =>
  v.state === 'stopped' || v.state === 'error' || v.stuck;

/** Why this choice can't be sent, or '' when it can. */
export function slotsBlocker(
  v: SandboxView,
  linux: number,
  macos: number,
): string {
  if (
    !Number.isInteger(linux) ||
    !Number.isInteger(macos) ||
    linux < 0 ||
    linux > LINUX_MAX ||
    macos < 0 ||
    macos > MACOS_MAX ||
    (linux === 0 && macos === 0)
  )
    return RANGE_TEXT;
  if (v.totals && v.totals.linux === linux && v.totals.macos === macos)
    return SAME_TEXT;
  return '';
}

export const pauseRequest = (requestId: string): SandboxRequest => ({
  action: 'pause',
  requestId,
});
export const resumeRequest = (requestId: string): SandboxRequest => ({
  action: 'resume',
  requestId,
});
export const repairRequest = (requestId: string): SandboxRequest => ({
  action: 'repair',
  requestId,
});
export const autoRequest = (
  on: boolean,
  requestId: string,
): SandboxRequest => ({
  action: 'auto',
  requestId,
  on,
});
/** Both counts, and the totals the person saw (the Sandbox refuses if they changed since). */
export function slotsRequest(
  v: SandboxView,
  linux: number,
  macos: number,
  requestId: string,
): SandboxRequest | null {
  return v.totals
    ? {
        action: 'slots',
        requestId,
        linux,
        macos,
        expected: { linux: v.totals.linux, macos: v.totals.macos },
      }
    : null;
}
