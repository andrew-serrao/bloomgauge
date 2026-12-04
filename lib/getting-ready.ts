// The "Getting ready" card on Overview: in-app Darkbloom setup's live steps, from
// GET /api/darkbloom-setup (native/darkbloom_setup.py, state()). Install, sign in (with the
// code, which only the app window receives), download (with progress), start, and Darkbloom's
// approval. Failures say what happened and offer Try again, a new code, a report, and, when a
// verification failed, plain words: try again or send a report (never a Terminal command). The
// card hands over once the Mac is
// serving. A Darkbloom setup leaves alone gets the checklist card instead (darkbloom-setup.ts).
import type { SetupCardState } from './darkbloom-setup';

export type SetupPhase =
  | 'consent'
  | 'blocked'
  | 'checking'
  | 'working'
  | 'waiting-approval'
  | 'paused'
  | 'failed'
  | 'done'
  | 'leave-alone'
  | 'removing';
export type StepStatus =
  | 'todo'
  | 'active'
  | 'done'
  | 'skipped'
  | 'failed'
  | 'waiting';
export type SetupStep = {
  id:
    | 'install'
    | 'signin'
    | 'download'
    | 'keepLoaded'
    | 'start'
    | 'approval'
    | 'manager';
  status: StepStatus;
  detail: string | null;
  progress: number | null;
  bytes: number | null;
  totalBytes: number | null;
  etaSeconds: number | null;
  estimateSeconds: number | null;
  code: string | null;
  url: string | null;
  error: string | null;
  expiresAt: number | null;
};
export type SetupFailure = {
  step: string;
  code: string;
  detail: string;
  fallback: boolean;
  fallbackText: string | null;
};
export type SetupState = {
  phase: SetupPhase;
  mode: string;
  steps: SetupStep[];
  failure: SetupFailure | null;
  consentGiven: boolean;
  manager: boolean;
  model: { id: string; name: string; sizeGB: number } | null;
  can: { agree: boolean; retry: boolean; newCode: boolean; cancel: boolean };
  blocker: string | null;
  leaveAlone: string | null;
  at: number;
};

const PHASES: readonly string[] = [
  'consent',
  'blocked',
  'checking',
  'working',
  'waiting-approval',
  'paused',
  'failed',
  'done',
  'leave-alone',
  'removing',
];
const STEP_IDS: readonly string[] = [
  'install',
  'signin',
  'download',
  'keepLoaded',
  'start',
  'approval',
  'manager',
];
const STATUSES: readonly string[] = [
  'todo',
  'active',
  'done',
  'skipped',
  'failed',
  'waiting',
];
/** Darkbloom's device codes: short, letters, digits and dashes (darkbloom_setup.USER_CODE). */
const CODE = /^[A-Za-z0-9-]{4,16}$/;
const TEXT = /^[^<>\u0000-\u001f]{1,400}$/;

/** A failed install check (native darkbloom_install.FALLBACK): BloomGauge installs Darkbloom
 * itself, so try again or report it. */
export const INSTALL_FAILED =
  'BloomGauge couldn’t finish installing Darkbloom. Press Try again. If it keeps failing, press Send report.';

type R = Record<string, unknown>;
const record = (v: unknown): v is R =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null;
const text = (v: unknown): string | null =>
  typeof v === 'string' && TEXT.test(v) ? v : null;

/** Darkbloom's sign-in page, for "Open again": its coordinator's verification_uri is the
 * console URL + "/link", else https://<its host>/link (device_auth.go). Exactly these two, as
 * the app allows (App.swift, isBloomHelpLink). */
export const APPROVE_PAGES: readonly string[] = [
  'https://console.darkbloom.dev/link',
  'https://api.darkbloom.dev/link',
];
export function approveAddress(value: unknown): string | null {
  return typeof value === 'string' && APPROVE_PAGES.includes(value)
    ? value
    : null;
}

function readStep(v: unknown): SetupStep | null {
  if (
    !record(v) ||
    !STEP_IDS.includes(v.id as string) ||
    !STATUSES.includes(v.status as string)
  )
    return null;
  const progress = num(v.progress);
  return {
    id: v.id as SetupStep['id'],
    status: v.status as StepStatus,
    detail: text(v.detail),
    progress: progress == null ? null : Math.min(1, Math.max(0, progress)),
    bytes: num(v.bytes),
    totalBytes: num(v.totalBytes),
    etaSeconds: num(v.etaSeconds),
    estimateSeconds: num(v.estimateSeconds),
    code: typeof v.code === 'string' && CODE.test(v.code) ? v.code : null,
    url: approveAddress(v.url),
    error: typeof v.error === 'string' ? v.error.slice(0, 40) : null,
    expiresAt: num(v.expiresAt),
  };
}

/** GET /api/darkbloom-setup, checked before anything is shown. */
export function readSetupState(value: unknown): SetupState | null {
  if (!record(value) || !PHASES.includes(value.phase as string)) return null;
  const v = value;
  if (!Array.isArray(v.steps)) return null;
  const steps = v.steps.map(readStep).filter((s): s is SetupStep => !!s);
  const f = record(v.failure) ? v.failure : null;
  const can = record(v.can) ? v.can : {};
  const consent = record(v.consent) ? v.consent : null;
  const choices = consent && record(consent.choices) ? consent.choices : {};
  const model = record(v.model) ? v.model : null;
  const requirements = record(v.requirements) ? v.requirements : {};
  return {
    phase: v.phase as SetupPhase,
    mode: typeof v.mode === 'string' ? v.mode : '',
    steps,
    failure:
      f && text(f.detail)
        ? {
            step: typeof f.step === 'string' ? f.step : 'setup',
            code:
              typeof f.code === 'string' ? f.code.slice(0, 40) : 'unexpected',
            detail: text(f.detail)!,
            fallback: f.fallback === true,
            fallbackText: text(f.fallbackText),
          }
        : null,
    consentGiven: consent?.given === true,
    manager: choices.manager === true,
    model:
      model &&
      typeof model.id === 'string' &&
      num(model.sizeGB) != null &&
      (model.sizeGB as number) > 0
        ? {
            id: model.id,
            name: text(model.name)?.slice(0, 80) || model.id,
            sizeGB: model.sizeGB as number,
          }
        : null,
    can: {
      agree: can.agree === true,
      retry: can.retry === true,
      newCode: can.newCode === true,
      cancel: can.cancel === true,
    },
    blocker:
      typeof requirements.blocker === 'string' ? requirements.blocker : null,
    leaveAlone: text(v.leaveAlone),
    at: num(v.at) ?? 0,
  };
}

export type CardKind =
  | 'getting-ready'
  | 'consent'
  | 'checklist'
  | 'removing'
  | 'none';

/** Which Overview card this state gets. `snapshotShows`: the checklist card's own rule (the
 * Mac hasn't served yet). Getting ready while an agreed setup runs, stopped, or waits for
 * Darkbloom's approval; the consent for a Mac BloomGauge can set up; the checklist for a
 * Darkbloom it leaves alone and for the rest (a macOS or memory blocker, which it explains). */
export function cardFor(
  state: SetupState | null,
  snapshotShows: boolean,
): CardKind {
  if (!state) return snapshotShows ? 'checklist' : 'none';
  if (state.phase === 'removing') return 'removing';
  // A setup the person agreed to since (even on a Mac that served before a removal).
  if (['working', 'failed', 'paused'].includes(state.phase))
    return 'getting-ready';
  if (!snapshotShows) return 'none';
  if (state.phase === 'waiting-approval')
    return state.consentGiven ? 'getting-ready' : 'checklist';
  if (state.phase === 'done' || state.phase === 'checking') return 'none';
  if (
    (state.phase === 'consent' ||
      (state.phase === 'blocked' && state.blocker === 'disk')) &&
    ['full', 'start-only', 'continue'].includes(state.mode)
  )
    return 'consent';
  return 'checklist';
}

/** What the area puts on screen, for the Earnings notice and "See the setup steps": the
 * Getting ready or consent card; for 'checklist' and 'none', the checklist card (rendered for
 * both), shown or opening on request (`checklistShown`: it says which). `pending`: the first
 * read, or the signature check of an installed Darkbloom, when the area shows nothing yet. */
export function onScreenFor(
  kind: CardKind,
  pending: boolean,
  checklistShown: boolean,
  hasChecklist: boolean,
): SetupCardState {
  if (pending) return { card: null, openable: false, pending: true };
  if (kind === 'getting-ready' || kind === 'consent')
    return { card: kind, openable: false, pending: false };
  if (kind === 'removing')
    return { card: null, openable: false, pending: false };
  return {
    card: checklistShown ? 'checklist' : null,
    openable: !checklistShown && hasChecklist,
    pending: false,
  };
}

/** Same words as the setup screen (darkbloom-consent.ts browserOpens). */
export const browserOpens = (seconds: number | null) =>
  `Your browser opens in ${about(seconds)}, once Darkbloom is verified.`;

/** "about 2 min", "about 25 min", "about 1 h 10 min". */
export function about(seconds: number | null): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 30)
    return 'under a minute';
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `about ${minutes} min`;
  const hours = Math.floor(minutes / 60),
    rest = Math.round((minutes % 60) / 5) * 5;
  return rest && rest < 60
    ? `about ${hours} h ${rest} min`
    : `about ${hours} h`;
}

const gbOf = (bytes: number) => Math.round(bytes / 1e8) / 10;

export type ReadyRow = {
  id: 'install' | 'signin' | 'download' | 'start' | 'approval';
  status: StepStatus;
  title: string;
  detail: string;
  /** "about 3 min" for a step still to come or under way. */
  time: string | null;
  /** 0-1 for a bar (the download, and the install's own download). */
  progress: number | null;
  /** "6.2 of 15.6 GB" under the bar. */
  amount: string | null;
  /** Sign in: the code to type in the browser, and the page to open again. */
  code: string | null;
  url: string | null;
  expiresAt: number | null;
  /** Offer "Get a new code" (an expired, refused or unreachable sign-in). */
  newCode: boolean;
};

const TITLES: Record<
  ReadyRow['id'],
  { todo: string; active: string; done: string }
> = {
  install: {
    todo: 'Install Darkbloom',
    active: 'Installing Darkbloom',
    done: 'Darkbloom installed',
  },
  signin: {
    todo: 'Sign in to Darkbloom',
    active: 'Sign in to Darkbloom',
    done: 'Signed in',
  },
  download: {
    todo: 'Download the model',
    active: 'Downloading the model',
    done: 'Model downloaded',
  },
  start: {
    todo: 'Start Darkbloom',
    active: 'Starting Darkbloom',
    done: 'Darkbloom running',
  },
  approval: {
    todo: 'Darkbloom approves this Mac',
    active: 'Waiting for Darkbloom to approve this Mac',
    done: 'Approved by Darkbloom',
  },
};

const DEFAULT_DETAIL: Record<ReadyRow['id'], string> = {
  install: 'Downloads Darkbloom and checks its signature.',
  signin: 'Your browser opens so you can sign in and approve this Mac.',
  download: 'Runs at the same time as sign-in.',
  start: 'Starts serving the model on this Mac.',
  approval:
    'Nothing to do: Darkbloom checks this Mac before it sends paid work. Usually minutes, sometimes a few hours.',
};

/** One plain line per row. The backend's own line where it adds something (a version, an
 * error); otherwise words that don't repeat the row's title. */
function rowDetail(
  id: ReadyRow['id'],
  status: StepStatus,
  step: SetupStep | undefined,
  signinDone: boolean,
): string {
  const own = step?.detail || null;
  if (status === 'failed') return own || 'This step stopped.';
  if (status === 'done' || status === 'skipped') {
    if (id === 'install')
      return own || 'Darkbloom is on this Mac, signed by Eigen Labs.';
    if (id === 'signin') return 'This Mac is linked to your Darkbloom account.';
    if (id === 'download') return 'On this Mac, ready to serve.';
    if (id === 'start')
      return 'Darkbloom runs in the background, also with this window closed.';
    return 'Darkbloom sends this Mac paid work now.';
  }
  if (status === 'active' || status === 'waiting') {
    if (id === 'signin')
      return step?.code
        ? 'Your browser opened Darkbloom’s page. Sign in (or create an account), check that it shows this code, and approve this Mac.'
        : 'Opening your browser. The code appears here in a few seconds.';
    if (id === 'download')
      return signinDone
        ? 'It continues where it left off if the Mac sleeps or restarts.'
        : 'It runs while you sign in.';
    if (id === 'start')
      return 'Darkbloom starts in the background and loads the model.';
    if (id === 'approval')
      return 'Nothing to do. Usually minutes: Darkbloom checks after 1 and 5 minutes, then every 10. Sometimes a few hours.';
    return own || DEFAULT_DETAIL[id];
  }
  return DEFAULT_DETAIL[id];
}

/** The five rows the card shows, each with its live status, time and progress. */
export function readyRows(state: SetupState, now: number): ReadyRow[] {
  const byId = new Map(state.steps.map((s) => [s.id, s]));
  const ids: ReadyRow['id'][] = [
    'install',
    'signin',
    'download',
    'start',
    'approval',
  ];
  return ids.map((id) => {
    const step = byId.get(id);
    const status: StepStatus = step?.status ?? 'todo';
    const finished = status === 'done' || status === 'skipped';
    const names = TITLES[id];
    let title = finished
      ? names.done
      : status === 'active' || status === 'waiting'
        ? names.active
        : names.todo;
    if (id === 'download' && state.model)
      title = finished
        ? `${state.model.name} downloaded`
        : `${status === 'active' ? 'Downloading' : 'Download'} ${state.model.name} (${state.model.sizeGB} GB)`;
    const running = status === 'active' || status === 'waiting';
    const time =
      finished || status === 'failed'
        ? null
        : running && step?.etaSeconds != null
          ? `${about(step.etaSeconds)} left`
          : step?.estimateSeconds
            ? about(step.estimateSeconds)
            : null;
    const total = step?.totalBytes ?? null;
    const bytes = step?.bytes ?? null;
    const showBar =
      running &&
      (id === 'download' || id === 'install') &&
      step?.progress != null;
    const signinDone = ['done', 'skipped'].includes(
      byId.get('signin')?.status ?? '',
    );
    let detail = rowDetail(id, status, step, signinDone);
    // BK Onboarding (Sep 30): sign-in waits for the verified install; say how long.
    const install = byId.get('install');
    const beforeBrowser =
      id === 'signin' &&
      status === 'todo' &&
      (install?.status === 'active' || install?.status === 'todo');
    if (beforeBrowser)
      detail = browserOpens(
        install.status === 'active' && install.etaSeconds != null
          ? install.etaSeconds
          : (install.estimateSeconds ?? 120),
      );
    if (state.phase === 'failed' && state.failure?.step === id)
      detail = 'Stopped at this step.'; // the reason is at the top of the card
    if (id === 'approval' && state.manager && !finished)
      detail += ' Then BloomGauge turns the Manager on.';
    const expired =
      id === 'signin' &&
      status === 'active' &&
      step?.expiresAt != null &&
      step.expiresAt < now;
    return {
      id,
      status,
      title,
      detail: expired
        ? 'The code expired. Get a new code to try again.'
        : detail,
      // Approval has no countdown; sign-in shows its code's expiry instead.
      time:
        ((id === 'approval' || id === 'signin') && running) || beforeBrowser
          ? null
          : time,
      progress: showBar ? step!.progress : null,
      amount:
        showBar && id === 'download' && bytes != null && total
          ? `${gbOf(bytes)} of ${gbOf(total)} GB`
          : null,
      code:
        id === 'signin' && status === 'active' && !expired
          ? (step?.code ?? null)
          : null,
      url:
        id === 'signin' && status === 'active' && !expired
          ? (step?.url ?? null)
          : null,
      expiresAt: id === 'signin' ? (step?.expiresAt ?? null) : null,
      newCode:
        id === 'signin' &&
        state.can.newCode &&
        (status === 'failed' || expired),
    };
  });
}

/** "2 of 5 done", or the time left while it works. */
export function readyProgress(rows: ReadyRow[]): string {
  const done = rows.filter(
    (r) => r.status === 'done' || r.status === 'skipped',
  ).length;
  return `${done} of ${rows.length} done`;
}

/** "Code expires in 14 min" (null once expired or unknown). */
export function codeExpiry(
  expiresAt: number | null,
  now: number,
): string | null {
  if (expiresAt == null) return null;
  const left = expiresAt - now;
  if (left <= 0) return null;
  const minutes = Math.ceil(left / 60);
  return minutes <= 1
    ? 'The code expires in a minute.'
    : `The code expires in ${minutes} min.`;
}

/** The card's heading and line for this phase. */
export function readyHeading(state: SetupState): {
  title: string;
  line: string;
} {
  switch (state.phase) {
    case 'failed':
      return {
        title: 'Setup stopped',
        line: state.failure?.detail || 'Something went wrong. Try again.',
      };
    case 'paused':
      return {
        title: 'Setup paused',
        line: 'Setup stopped before it finished. It continues where it left off.',
      };
    case 'waiting-approval':
      return {
        title: 'Almost there',
        line: 'You can close this window: BloomGauge keeps watching from the menu bar.',
      };
    default:
      return {
        title: 'Getting this Mac ready to earn',
        line: 'You can close this window: BloomGauge keeps going from the menu bar.',
      };
  }
}

export const newCodeRequest = (requestId: string) => ({
  action: 'new-code' as const,
  requestId,
});
export const retryRequest = (requestId: string) => ({
  action: 'retry' as const,
  requestId,
});
