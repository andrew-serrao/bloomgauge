'use client';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  FORCE_RESTART,
  FORCE_RESTART_CONFIRM_TEXT,
  FORCE_RESTART_CONFIRM_TITLE,
  forceRestartAnswer,
  forceRestartRequest,
  stuckNotice,
} from '@/lib/stuck-request';

/** Under the Overview's "Working on a request for N min" once Darkbloom has worked on one request
 * past the long-request line (12 minutes, or the model's own): "Long request" (still working) or
 * "Looks stuck" (hung), and Force restart ends it (asks first; the Mac checks again before it
 * sends anything). Nothing shows for a request that is not that long. */
export function StuckRequest({ serving }: { serving: unknown }) {
  const [asking, setAsking] = useState(false);
  const [sending, setSending] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const notice = stuckNotice(serving);
  if (!notice) return null;

  async function forceRestart() {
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
    setSaid(forceRestartAnswer(value).text);
    setSending(false);
    setAsking(false);
  }

  return (
    <div className="home-stuck" role="group" aria-label={notice.title}>
      <p className="home-stuck-line">
        <strong>{notice.title}.</strong> {notice.text}
      </p>
      {asking ? (
        <div className="notice provider-confirm" role="group" aria-live="polite">
          <strong>{FORCE_RESTART_CONFIRM_TITLE}</strong>
          <p>{FORCE_RESTART_CONFIRM_TEXT}</p>
          <div className="provider-actions">
            <Button
              variant="outline"
              disabled={sending}
              onClick={() => void forceRestart()}
            >
              {sending ? 'Sending…' : 'Force restart now'}
            </Button>
            <Button
              variant="ghost"
              disabled={sending}
              onClick={() => setAsking(false)}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <Button variant="outline" size="sm" onClick={() => setAsking(true)}>
          {FORCE_RESTART}
        </Button>
      )}
      {said && (
        <output className="small muted" aria-live="polite">
          {said}
        </output>
      )}
    </div>
  );
}
