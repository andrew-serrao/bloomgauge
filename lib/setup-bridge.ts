// Setup → the Mac app (App.swift, `bloomSetup` message handler): Open at Login, the
// notification permission, the Software Update button and "Move and reopen" (step 0: the app
// copies itself into Applications, reopens from there and ejects its disk image). The app answers with a
// `bloom-setup-result` DOM event carrying the same request ID. In a browser (the phone,
// development) there is no bridge, and in the app's setup preview nothing is changed
// ('preview').

export type LoginItemState = 'on' | 'off' | 'approval' | 'preview';
export type SetupReply = {
  requestId: string;
  openAtLogin: LoginItemState;
  /** software-update: System Settings opened. */
  opened: boolean;
  /** move-to-applications: the copy is in place and the app is about to reopen from it. */
  moved: boolean;
  /** watch: the other Mac's dashboard now fills the window, remembered as home. */
  watching: boolean;
};
export type SetupAction =
  | 'status'
  | 'software-update'
  | 'finish'
  | 'move-to-applications'
  | 'watch'
  | 'stop-watching';

export const SETUP_RESULT_EVENT = 'bloom-setup-result';
const STATES: readonly string[] = ['on', 'off', 'approval', 'preview'];

type Handler = { postMessage: (message: unknown) => void };
type NativeWindow = Window & {
  webkit?: { messageHandlers?: { bloomSetup?: Handler } };
};

/** The app's handler, or null outside the Mac app. */
export function setupBridge(scope: unknown = globalThis): Handler | null {
  const handler = (scope as NativeWindow | undefined)?.webkit?.messageHandlers
    ?.bloomSetup;
  return handler && typeof handler.postMessage === 'function' ? handler : null;
}

export function readSetupReply(value: unknown): SetupReply | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.requestId !== 'string' ||
    !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v.requestId) ||
    typeof v.openAtLogin !== 'string' ||
    !STATES.includes(v.openAtLogin) ||
    (v.opened !== undefined && typeof v.opened !== 'boolean') ||
    (v.moved !== undefined && typeof v.moved !== 'boolean') ||
    (v.watching !== undefined && typeof v.watching !== 'boolean')
  )
    return null;
  return {
    requestId: v.requestId,
    openAtLogin: v.openAtLogin as LoginItemState,
    opened: v.opened === true,
    moved: v.moved === true,
    watching: v.watching === true,
  };
}

/** Sends one command and waits for its answer (null: no app, or no answer in time). */
export function sendSetup(
  action: SetupAction,
  extra: Record<string, boolean | string> = {},
  timeoutMs = 8000,
  scope: Window & typeof globalThis = window,
): Promise<SetupReply | null> {
  const handler = setupBridge(scope);
  if (!handler) return Promise.resolve(null);
  const requestId = scope.crypto.randomUUID();
  return new Promise((resolve) => {
    const done = (reply: SetupReply | null) => {
      scope.removeEventListener(SETUP_RESULT_EVENT, listener);
      clearTimeout(timer);
      resolve(reply);
    };
    const listener = (event: Event) => {
      const reply = readSetupReply((event as CustomEvent).detail);
      if (reply?.requestId === requestId) done(reply);
    };
    const timer = setTimeout(() => done(null), timeoutMs);
    scope.addEventListener(SETUP_RESULT_EVENT, listener);
    try {
      handler.postMessage({ action, requestId, ...extra });
    } catch {
      done(null);
    }
  });
}

/** One plain line for the Open at Login state after a change. */
export function loginItemNote(state: LoginItemState | null): string {
  switch (state) {
    case 'on':
      return 'Open at Login is on.';
    case 'approval':
      return 'Allow BloomGauge in System Settings → General → Login Items to finish turning on Open at Login.';
    case 'preview':
      return 'Setup preview: Open at Login was not changed.';
    case 'off':
      return 'Open at Login could not be turned on. Move BloomGauge into Applications, then use BloomGauge → Open at Login.';
    default:
      return '';
  }
}
