'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  CONFIRM_LABELS,
  DARKBLOOM_API_CONSOLE,
  KEY_SHAPE_HINT,
  NUDGE_HOW,
  NUDGE_KEY_ACTION,
  NUDGE_KEY_PATH,
  NUDGE_KEY_SECTION,
  NUDGE_PHONE_SETUP,
  NUDGE_WHY,
  QUESTIONS,
  SET_UP_TEST_MY_MAC,
  TEST_MY_MAC,
  changeRequest,
  looksLikeKey,
  readNudgeKey,
  testButtonLabel,
  testLine,
  testWait,
  type NudgeChange,
  type NudgeKeyView,
} from '@/lib/nudge-key';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  useAppNavigation,
  useRequestedSection,
  useScreenActive,
} from './app-navigation';
import { countFeature } from '@/lib/feature-counts';
import { scrollWhenShown } from '@/lib/scroll-when-shown';
import { ActionRow, FoldRow } from './std-rows';

const clock = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });
const UNCONFIRMED = 'Could not confirm the change. Try again.';
/** Test my Mac's row line with a key saved and nothing sent yet, and without a key. */
const TEST_LINE = 'Sends Darkbloom one test request for this Mac.';
const NEEDS_KEY_LINE = 'Needs a Darkbloom API key, once.';

async function nudgeRequest(
  body?: unknown,
  timeoutMs = 15000,
): Promise<NudgeKeyView> {
  const response = await fetch(NUDGE_KEY_PATH, {
    method: body ? 'POST' : 'GET',
    cache: 'no-store',
    signal: AbortSignal.timeout(timeoutMs),
    ...(body
      ? {
          headers: {
            'Content-Type': 'application/json',
            'X-Bloom-Action': NUDGE_KEY_ACTION,
          },
          body: JSON.stringify(body),
        }
      : {}),
  });
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok)
    throw new Error(
      value &&
        typeof value === 'object' &&
        'error' in value &&
        typeof value.error === 'string'
        ? value.error
        : UNCONFIRMED,
    );
  const view = readNudgeKey(value);
  if (!view) throw new Error(UNCONFIRMED);
  return view;
}

/** A Test my Mac button elsewhere asked for the section: Control → Now opens it and
 * scrolls to it when the section next shows (the menu bar does the same with "#nudge-key"). */
let revealWanted = false;
export const NUDGE_REVEAL_EVENT = 'bloom:nudge-reveal';
export function revealNudgeKey() {
  revealWanted = true;
  window.dispatchEvent(new Event(NUDGE_REVEAL_EVENT));
}
/** A reveal is waiting (the flag, or "#nudge-key" in the URL). */
export function nudgeRevealWanted(): boolean {
  try {
    return revealWanted || window.location.hash === `#${NUDGE_KEY_SECTION}`;
  } catch {
    return revealWanted;
  }
}
function takeReveal(): boolean {
  let wanted = revealWanted;
  revealWanted = false;
  try {
    if (window.location.hash === `#${NUDGE_KEY_SECTION}`) {
      wanted = true;
      history.replaceState(
        null,
        '',
        window.location.pathname + window.location.search,
      );
    }
  } catch {
    // No history access (a test, a sandbox): the flag alone decides.
  }
  return wanted;
}

/** The nudge key's state and the one handler every Test my Mac shares (the section, Why not
 * earning?, the Overview ⋯ menu): the view polled while on screen, a confirmation for every
 * change, the request, and the result line. */
function useNudgeKey() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<NudgeKeyView | null>(null);
  const [key, setKey] = useState('');
  const [confirming, setConfirming] = useState<NudgeChange | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [now, setNow] = useState(() => Date.now() / 1000);

  const refresh = useCallback(async () => {
    try {
      setView(await nudgeRequest());
      setNow(Date.now() / 1000);
    } catch {
      // Unavailable or refused (the phone): the section keeps what it showed (or stays hidden).
    }
  }, []);
  useEffect(() => {
    if (active && visible) void refresh();
  }, [active, visible, refresh]);

  const sending = view?.test?.state === 'sending';
  const waiting = !!view?.nextTestAt && view.nextTestAt > now;
  useEffect(() => {
    // While a test is on its way: its result. Until the next one may go: the button.
    if (!active || !visible || (!sending && !waiting)) return;
    const timer = setTimeout(
      () => (sending ? void refresh() : setNow(Date.now() / 1000)),
      sending ? 3000 : 10000,
    );
    return () => clearTimeout(timer);
  }, [active, visible, sending, waiting, now, view, refresh]);

  function ask(change: NudgeChange) {
    if (change === 'save' && !looksLikeKey(key)) {
      setError(KEY_SHAPE_HINT);
      return;
    }
    setError('');
    setConfirming(change);
  }

  async function confirm() {
    const change = confirming;
    if (!change || busy) return;
    setBusy(true);
    setError('');
    try {
      // A locked Keychain asks for the Mac's password first: give it time.
      const next = await nudgeRequest(
        changeRequest(change, key, crypto.randomUUID()),
        change === 'test' ? 15000 : 75000,
      );
      setView(next);
      setNow(Date.now() / 1000);
      if (change === 'save') setKey('');
      if (change === 'test') countFeature('action.test_my_mac');
      if (change === 'save') countFeature('action.nudge_key_saved');
    } catch (e) {
      setError(
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : 'The reply was interrupted. Checking again…',
      );
      void refresh();
    } finally {
      setBusy(false);
      setConfirming(null);
    }
  }

  const line = view ? testLine(view, clock) : null;
  const wait = view ? testWait(view, now, clock) : null;
  return {
    active,
    view,
    key,
    setKey,
    confirming,
    setConfirming,
    busy,
    error,
    setError,
    sending,
    line,
    wait,
    ask,
    confirm,
  };
}

/** Test my Mac away from the section (beta 55): on Why not earning? and in the Overview ⋯
 * menu. The same handler and words as the section's button; with no key saved it leads to
 * the section instead. On the phone too (1.60); nothing in the setup
 * preview. `menu`: inside a role="menu" (buttons are menu items, the line is a note). */
export function TestMyMac({ menu = false }: { menu?: boolean }) {
  const { navigate } = useAppNavigation();
  const n = useNudgeKey();
  const label = testButtonLabel(n.view);
  if (!label || !n.view) return null;
  const role = menu ? 'menuitem' : undefined;
  const confirmTest = () => void n.confirm();
  if (!n.view.saved)
    return (
      <button
        type="button"
        role={role}
        className={menu ? undefined : 'test-my-mac'}
        onClick={() => {
          revealNudgeKey();
          navigate('now');
        }}
      >
        {label}
      </button>
    );
  const text =
    n.confirming === 'test'
      ? QUESTIONS.test
      : n.error || n.line || n.wait || null;
  return (
    <div className={menu ? 'layout-menu-group' : 'test-my-mac'}>
      {n.confirming === 'test' ? (
        <>
          <button
            type="button"
            role={role}
            disabled={n.busy}
            onClick={confirmTest}
          >
            {n.busy ? 'Working…' : CONFIRM_LABELS.test}
          </button>
          <button
            type="button"
            role={role}
            disabled={n.busy}
            onClick={() => n.setConfirming(null)}
          >
            Cancel
          </button>
        </>
      ) : (
        <button
          type="button"
          role={role}
          disabled={n.busy || n.sending || !!n.wait}
          onClick={() => n.ask('test')}
        >
          {label}
        </button>
      )}
      {text && (
        <output className={menu ? 'layout-menu-note' : 'small muted'}>
          {text}
        </output>
      )}
    </div>
  );
}

/** Control → Now → This Mac: Test my Mac as a row, on the Mac and the owner's phone. With a key
 * saved, Test asks first and then sends one test request. The key itself (saved in the Keychain,
 * never shown again, and Remove) is the row's fold-out on the Mac, opened by Set up or a link;
 * every change asks first. Hidden where the Mac can't use its Keychain (setup
 * preview). The phone sets nothing up: its row says to do that on the Mac. */
export function TestMyMacRow() {
  const n = useNudgeKey();
  const { view, key, setKey, confirming, busy, error, sending, line, wait } = n;
  const fold = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  const available = !!view?.available;
  // now#nudge-key (the menu bar, an old link) opens the key's fold-out.
  const asked = useRequestedSection(NUDGE_KEY_SECTION);
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);
  useEffect(() => {
    // Asked for from elsewhere (Test my Mac without a key, the menu bar): open and show it.
    if (!n.active || !available || !takeReveal()) return;
    setOpen(true);
    scrollWhenShown(() => fold.current, {
      block: 'start',
      behavior: 'smooth',
    });
  }, [n.active, available]);

  if (!view?.available) return null;
  const saved = view.saved === true;
  // The key's setup is the Mac's (its Keychain): the phone has no fold-out.
  const keyFold = !view.remote && view.saved !== null;
  const rowLine =
    view.saved === false && view.remote
      ? NUDGE_PHONE_SETUP
      : view.saved === null
        ? 'Couldn’t check your Keychain. Try again shortly.'
        : saved
          ? [line, wait].filter(Boolean).join(' ') || TEST_LINE
          : NEEDS_KEY_LINE;
  return (
    <ActionRow
      label={TEST_MY_MAC}
      line={rowLine}
      action={saved ? 'Test' : keyFold ? 'Set up' : undefined}
      actionLabel={saved ? TEST_MY_MAC : SET_UP_TEST_MY_MAC}
      disabled={saved ? busy || sending || !!wait || !!confirming : busy}
      onAction={() => {
        if (saved) n.ask('test');
        else {
          setOpen(true);
          scrollWhenShown(() => fold.current, { block: 'nearest' });
        }
      }}
    >
      {confirming === 'test' && (
        <div className="notice" aria-live="polite">
          <p>{QUESTIONS.test}</p>
          <div className="provider-actions">
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => void n.confirm()}
            >
              {busy ? 'Working…' : CONFIRM_LABELS.test}
            </Button>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => n.setConfirming(null)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {keyFold && (
        <FoldRow
          id={NUDGE_KEY_SECTION}
          detailsRef={fold}
          className="nudge-key"
          open={open}
          onToggle={setOpen}
          label="Darkbloom API key"
          line={saved ? 'Saved in this Mac’s Keychain' : 'Not set up'}
        >
          {saved ? (
            <>
              <p>{NUDGE_WHY}</p>
              {!view.remote && (
                <div className="provider-actions">
                  <Button
                    variant="outline"
                    disabled={busy || sending}
                    onClick={() => n.ask('remove')}
                  >
                    Remove key
                  </Button>
                </div>
              )}
            </>
          ) : (
            <form
              className="nudge-key-form"
              onSubmit={(event) => {
                event.preventDefault();
                n.ask('save');
              }}
            >
              <p>
                {NUDGE_WHY} {NUDGE_HOW}{' '}
                <a
                  className="text-link"
                  href={DARKBLOOM_API_CONSOLE}
                  target="_blank"
                  rel="noreferrer"
                >
                  Darkbloom API console <ArrowUpRight size={14} />
                </a>
              </p>
              <label htmlFor="nudge-key-value">
                Darkbloom API key
                <input
                  id="nudge-key-value"
                  type="password"
                  autoComplete="off"
                  autoCapitalize="off"
                  autoCorrect="off"
                  spellCheck={false}
                  maxLength={300}
                  value={key}
                  disabled={busy}
                  onChange={(event) => {
                    setKey(event.target.value);
                    n.setError('');
                    n.setConfirming(null);
                  }}
                />
              </label>
              <div className="provider-actions">
                <Button
                  variant="outline"
                  disabled={busy || !key.trim()}
                  onClick={() => n.ask('save')}
                >
                  Save key
                </Button>
              </div>
            </form>
          )}
          {confirming && confirming !== 'test' && (
            <div className="notice" aria-live="polite">
              <p>{QUESTIONS[confirming]}</p>
              <div className="provider-actions">
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => void n.confirm()}
                >
                  {busy ? 'Working…' : CONFIRM_LABELS[confirming]}
                </Button>
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => n.setConfirming(null)}
                >
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </FoldRow>
      )}
      {error && (
        <p className="notice" role="status">
          {error}
        </p>
      )}
    </ActionRow>
  );
}
