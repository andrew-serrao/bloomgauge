// "Sign in to Darkbloom" for a Mac whose Darkbloom login went missing or expired (Andrew, Oct 1:
// "Avoid requiring users to use terminal commands themselves if possible"). A Mac that served
// before has no setup card, so the Earnings notice (and Why not earning?) offers the button. It
// runs in-app setup's own sign-in step (native/darkbloom_setup.py relogin_*): the same
// `darkbloom login`, the code shown here, approval in the browser. An expired login is checked
// once more and signed out first; then Darkbloom restarts (or starts, if this Mac is set up to
// serve and you didn't stop it) so it uses the new login. Mac only: the phone gets 404 and says
// where to do it.

export const SIGNIN_PATH = '/api/darkbloom-setup/signin';
export const SIGNIN_ACTION = 'darkbloom-signin';
export const SIGNIN_LABEL = 'Sign in to Darkbloom';
/** The phone's words: no button there, and never the Darkbloom app or Terminal. */
export const PHONE_SIGNIN =
  'Sign in again from BloomGauge on your Mac (Earnings → Overview → Sign in to Darkbloom).';

export type LoginProblem = 'missing' | 'expired';

/** The collector's earnings errors for a login (native/collector.py earnings_loop). */
export function loginProblem(
  error: string | null | undefined,
): LoginProblem | null {
  if (typeof error !== 'string') return null;
  if (error.startsWith('No Darkbloom login found')) return 'missing';
  if (error.startsWith('Login expired')) return 'expired';
  return null;
}

/** The Earnings notice for a login problem: what's wrong in a few words; on the phone, also
 * where to fix it (the Mac's button). 'neutral': before the page knows where it is. */
export function loginNotice(
  problem: LoginProblem,
  place: 'mac' | 'phone' | 'neutral',
): string {
  const expired = 'Your Darkbloom login expired.';
  if (place === 'phone')
    return `${problem === 'missing' ? 'No Darkbloom login found.' : expired} ${PHONE_SIGNIN}`;
  if (problem === 'expired') return expired;
  return place === 'mac'
    ? 'No Darkbloom login found on this Mac.'
    : 'No Darkbloom login found.';
}

export type SignInStep =
  | 'check'
  | 'signout'
  | 'signin'
  | 'signed-in'
  | 'wait'
  | 'restart'
  | 'start';
export type SignInRun = {
  id: string;
  status: 'working' | 'done' | 'failed' | 'stopped';
  step: SignInStep | null;
  detail: string | null;
  code: string | null;
  url: string | null;
  expiresAt: number | null;
  error: string | null;
  outcome: string | null;
  /** Signed in, but Darkbloom didn't restart: Try again restarts it only. */
  retry: boolean;
  startedAt: number | null;
  endedAt: number | null;
};
export type SignInView = {
  login: LoginProblem | null;
  offer: boolean;
  reason: string | null;
  running: boolean;
  run: SignInRun | null;
  at: number;
};

type R = Record<string, unknown>;
const record = (v: unknown): v is R =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null;
const TEXT = /^[^<>\u0000-\u001f]{1,400}$/;
const text = (v: unknown): string | null =>
  typeof v === 'string' && TEXT.test(v) ? v : null;
/** Darkbloom's device codes (darkbloom_setup.USER_CODE). */
const CODE = /^[A-Za-z0-9-]{4,16}$/;
/** Darkbloom's approve pages, exactly as the app allows them (getting-ready.ts APPROVE_PAGES). */
const APPROVE_PAGES: readonly string[] = [
  'https://console.darkbloom.dev/link',
  'https://api.darkbloom.dev/link',
];
const STEPS: readonly string[] = [
  'check',
  'signout',
  'signin',
  'signed-in',
  'wait',
  'restart',
  'start',
];
const STATUSES: readonly string[] = ['working', 'done', 'failed', 'stopped'];

function readRun(v: unknown): SignInRun | null {
  if (
    !record(v) ||
    typeof v.id !== 'string' ||
    !STATUSES.includes(v.status as string)
  )
    return null;
  return {
    id: v.id.slice(0, 64),
    status: v.status as SignInRun['status'],
    step: STEPS.includes(v.step as string) ? (v.step as SignInStep) : null,
    detail: text(v.detail),
    code: typeof v.code === 'string' && CODE.test(v.code) ? v.code : null,
    url:
      typeof v.url === 'string' && APPROVE_PAGES.includes(v.url) ? v.url : null,
    expiresAt: num(v.expiresAt),
    error: typeof v.error === 'string' ? v.error.slice(0, 40) : null,
    outcome: typeof v.outcome === 'string' ? v.outcome.slice(0, 40) : null,
    retry: v.retry === true,
    startedAt: num(v.startedAt),
    endedAt: num(v.endedAt),
  };
}

/** GET /api/darkbloom-setup/signin, checked before anything is shown. */
export function readSignInView(value: unknown): SignInView | null {
  if (!record(value) || typeof value.offer !== 'boolean') return null;
  return {
    login:
      value.login === 'missing' || value.login === 'expired'
        ? value.login
        : null,
    offer: value.offer,
    reason: text(value.reason),
    running: value.running === true,
    run: readRun(value.run),
    at: num(value.at) ?? 0,
  };
}

export const startRequest = (requestId: string) => ({
  action: 'start' as const,
  requestId,
});
export const cancelRequest = (requestId: string) => ({
  action: 'cancel' as const,
  requestId,
});

/** POST /api/darkbloom-setup/signin. Throws with the collector's words when it refuses (a
 * BloomGauge command or Guardian repair running: 409 'busy', nothing was sent). */
export async function postSignIn(
  body: ReturnType<typeof startRequest> | ReturnType<typeof cancelRequest>,
  fetcher: typeof fetch = fetch,
): Promise<SignInView | null> {
  const response = await fetcher(SIGNIN_PATH, {
    method: 'POST',
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': SIGNIN_ACTION,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  let result: unknown = null;
  try {
    result = await response.json();
  } catch {
    /* No body. */
  }
  if (!response.ok)
    throw Error(
      record(result) && typeof result.error === 'string'
        ? result.error
        : 'BloomGauge couldn’t start signing in. Try again.',
    );
  return readSignInView(result);
}

/** The panel's main line for a run: in-app setup's own words while it waits for the browser
 * (getting-ready.ts), else what the Mac says. */
export function signInLine(run: SignInRun): string {
  if (run.status === 'working') {
    if (run.step === 'signin')
      return run.code
        ? 'Your browser opened Darkbloom’s page. Sign in (or create an account), check that it shows this code, and approve this Mac.'
        : 'Opening your browser. The code appears here in a few seconds.';
    if (run.step === 'check' || run.step === null)
      return 'Checking your Darkbloom login…';
    if (run.step === 'signed-in') return 'Signed in.';
  }
  return run.detail || 'Signing in to Darkbloom…';
}

/** The run's buttons: Cancel while it waits (for the browser, or for another change to finish
 * before the restart); afterwards a new code (the code expired, or the sign-in wasn't approved
 * or didn't reach Darkbloom), Try again, or Close. */
export function signInActions(
  run: SignInRun,
  offer: boolean,
): { cancel: boolean; again: string | null; close: boolean } {
  if (run.status === 'working')
    return {
      cancel: [null, 'check', 'signin', 'wait'].includes(run.step),
      again: null,
      close: false,
    };
  const newCode = ['expired', 'denied', 'unreachable'].includes(
    run.error ?? '',
  );
  return {
    cancel: false,
    again:
      offer && run.status !== 'done'
        ? newCode
          ? 'Get a new code'
          : 'Try again'
        : null,
    close: true,
  };
}

/** "The code expires in 14 min." (null once expired or unknown); same as Getting ready. */
export function signInExpiry(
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
