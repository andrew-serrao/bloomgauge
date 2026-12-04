'use client';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  APP_RESTART_ACTION,
  APP_RESTART_PATH,
  BACK,
  BACK_SOON,
  DARKBLOOM_HINT,
  RESTART_APP,
  RESTART_APP_TEXT,
  RESTART_DARKBLOOM,
  appRestartLine,
  appRestartRequest,
  readAppRestart,
  restartDarkbloomAnswer,
  restartDarkbloomConfirmation,
  restartAppHint,
  restartAppTitle,
  type AppRestartView,
} from '@/lib/this-mac-actions';
import { validManualControl, type ManualControl } from '@/lib/manual-control';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  RESTART_BUSY_TEXT,
  RESTART_DROP,
  RESTART_WAIT,
  forceRestartAnswer,
  forceRestartRequest,
  readMayBeStuck,
} from '@/lib/stuck-request';
import { useScreenActive } from './app-navigation';
import { TestMyMacRow } from './nudge-key';
import { ActionRow, StdCard, StdRows } from './std-rows';

type Row = 'app' | 'darkbloom';

async function readRestart(signal?: AbortSignal): Promise<AppRestartView> {
  const response = await fetch(APP_RESTART_PATH, { cache: 'no-store', signal });
  const view = readAppRestart(await response.json().catch(() => null));
  if (!response.ok || !view) throw new Error('unavailable');
  return view;
}

/** Control › Now's This Mac card (1.60, Andrew Oct 14: "somewhere more obvious than hidden three
 * layers down"; 1.62: one card, one row each). Restart BloomGauge, Restart Darkbloom and Test my
 * Mac, on the Mac and the owner's phone alike; each asks first, and its answer shows under its
 * own row. */
export function ThisMacActions({ serving = null }: { serving?: unknown }) {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [restart, setRestart] = useState<AppRestartView | null>(null);
  const [control, setControl] = useState<ManualControl | null>(null);
  const [asking, setAsking] = useState<Row | null>(null);
  const [sending, setSending] = useState(false);
  // The last answer, under the row it answers.
  const [said, setSaid] = useState<{ row: Row; text: string } | null>(null);
  // Set once the Mac stopped answering after a restart: its first answer after that reloads.
  const away = useRef(false);
  // Asked and not back yet: an unreachable Mac then means the restart is under way.
  const restartingRef = useRef(false);
  restartingRef.current = restart?.state === 'restarting';

  useEffect(() => {
    if (!active || !visible) return;
    let stopped = false;
    const load = async () => {
      try {
        const view = await readRestart(AbortSignal.timeout(5000));
        if (stopped) return;
        if (away.current) {
          away.current = false;
          setSaid({ row: 'app', text: BACK });
          window.location.reload();
          return;
        }
        setRestart(view);
      } catch {
        // Unreachable: while restarting, that's the restart itself.
        if (!stopped && restartingRef.current) away.current = true;
        // (Only once it was handed over: a held ask can wait 15 min through a phone's
        // network blip, and that must not reload the page.)
      }
      try {
        const response = await fetch('/api/model-control', {
          cache: 'no-store',
          signal: AbortSignal.timeout(5000),
        });
        const value: unknown = await response.json().catch(() => null);
        if (!stopped && response.ok && validManualControl(value))
          setControl(value);
      } catch {
        // The picker below says why; this row keeps what it had.
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 3000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [active, visible]);

  async function restartApp() {
    setSending(true);
    try {
      const response = await fetch(APP_RESTART_PATH, {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': APP_RESTART_ACTION,
        },
        body: JSON.stringify(appRestartRequest(crypto.randomUUID())),
      });
      const value: unknown = await response.json().catch(() => null);
      const view = readAppRestart(value);
      if (view) setRestart(view);
      else
        setSaid({
          row: 'app',
          text:
            value && typeof value === 'object' && 'error' in value
              ? String((value as { error: unknown }).error)
              : 'Your Mac could not be asked. Try again in a moment.',
        });
    } catch {
      setSaid({
        row: 'app',
        text: 'Your Mac could not be asked. Try again in a moment.',
      });
    }
    setSending(false);
    setAsking(null);
  }

  const model = control?.providerControl?.model ?? control?.currentModel ?? null;
  const name =
    (model && control?.models.find((m) => m.id === model)?.name) || model;

  async function restartDarkbloom() {
    if (!model) return;
    setSending(true);
    let value: unknown = null;
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify({
          action: 'restart-darkbloom',
          requestId: crypto.randomUUID(),
          model,
        }),
      });
      value = await response.json().catch(() => null);
    } catch {
      value = null;
    }
    setSaid({ row: 'darkbloom', text: restartDarkbloomAnswer(value).text });
    setSending(false);
    setAsking(null);
  }

  // One request is past the long-request line (12 minutes, or the model's own): Restart Darkbloom
  // then offers waiting for it or `darkbloom restart --force` (the same Force restart as the
  // Overview's notice).
  const longRequest = readMayBeStuck(serving);

  async function forceRestartDarkbloom() {
    setSending(true);
    let value: unknown = null;
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify(forceRestartRequest(crypto.randomUUID())),
      });
      value = await response.json().catch(() => null);
    } catch {
      value = null;
    }
    setSaid({ row: 'darkbloom', text: forceRestartAnswer(value).text });
    setSending(false);
    setAsking(null);
  }

  const updateWaiting = !!restart?.updateWaiting;
  const appLine =
    away.current && restartingRef.current ? BACK_SOON : appRestartLine(restart);
  const running = control?.providerControl?.status === 'running';

  // Asks first: under the row, with the action's own words.
  const confirm = (row: Row) =>
    asking === row && (
      <div className="notice provider-confirm" role="group" aria-live="polite">
        <strong>
          {row === 'app'
            ? restartAppTitle(updateWaiting)
            : `${RESTART_DARKBLOOM}?`}
        </strong>
        <p>
          {row === 'app'
            ? RESTART_APP_TEXT
            : restartDarkbloomConfirmation(name ?? 'this Mac')}
          {row === 'darkbloom' && longRequest ? ` ${RESTART_BUSY_TEXT}` : ''}
        </p>
        <div className="provider-actions">
          <Button
            variant="outline"
            disabled={sending}
            onClick={() =>
              void (row === 'app' ? restartApp() : restartDarkbloom())
            }
          >
            {sending
              ? 'Sending…'
              : row === 'app'
                ? updateWaiting
                  ? 'Restart and update'
                  : RESTART_APP
                : longRequest
                  ? RESTART_WAIT
                  : 'Restart now'}
          </Button>
          {row === 'darkbloom' && longRequest && (
            <Button
              variant="outline"
              disabled={sending}
              onClick={() => void forceRestartDarkbloom()}
            >
              {RESTART_DROP}
            </Button>
          )}
          <Button
            variant="ghost"
            disabled={sending}
            onClick={() => setAsking(null)}
          >
            Cancel
          </Button>
        </div>
      </div>
    );
  // The last answer, under the row it answers (BloomGauge's own restart state first).
  const answer = (row: Row) => {
    const text =
      row === 'app' && appLine ? appLine : said?.row === row ? said.text : null;
    return (
      text && (
        <output className="small muted" aria-live="polite">
          {text}
        </output>
      )
    );
  };

  return (
    <StdCard title="This Mac" className="this-mac-actions">
      <StdRows>
        <ActionRow
          label={RESTART_APP}
          line={restartAppHint(updateWaiting)}
          action="Restart"
          actionLabel={RESTART_APP}
          disabled={
            sending ||
            restart?.state === 'restarting' ||
            restart?.state === 'waiting'
          }
          onAction={() => setAsking('app')}
        >
          {confirm('app')}
          {answer('app')}
        </ActionRow>
        <ActionRow
          label={RESTART_DARKBLOOM}
          line={DARKBLOOM_HINT}
          action="Restart"
          actionLabel={RESTART_DARKBLOOM}
          disabled={sending || !running || !model}
          onAction={() => setAsking('darkbloom')}
        >
          {confirm('darkbloom')}
          {answer('darkbloom')}
        </ActionRow>
        <TestMyMacRow />
      </StdRows>
    </StdCard>
  );
}
