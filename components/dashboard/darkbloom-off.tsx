'use client';

// "Darkbloom is off" with one Start Darkbloom button, above every screen of this Mac while
// Darkbloom is stopped (Andrew, Nov 6). The menu bar has the same Start (menubar-panel.tsx). Both
// send the model controls' Start (lib/darkbloom-start.ts says what it does on the Mac).
import { Power } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import {
  OFF_TITLE,
  START_LABEL,
  START_LOST,
  START_NOTE,
  STARTING_LABEL,
  darkbloomOff,
  startBlocker,
  startRequest,
  startResult,
  startWorking,
} from '@/lib/darkbloom-start';
import { type ManualControl, validManualControl } from '@/lib/manual-control';

const READ_MS = 5000;

export function DarkbloomOff({ active }: { active: boolean }) {
  const [manual, setManual] = useState<ManualControl | null>(null);
  const [sentId, setSentId] = useState<string | null>(null);
  const [sentAt, setSentAt] = useState(0);
  const [sending, setSending] = useState(false);
  const [said, setSaid] = useState('');
  // When the last reading came in (set beside it, never read from the clock during render).
  const [clock, setClock] = useState(0);
  const pending = useRef(false);

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    const load = async () => {
      try {
        const response = await fetch('/api/model-control', {
          cache: 'no-store',
          signal: AbortSignal.timeout(5000),
        });
        const value: unknown = await response.json().catch(() => null);
        if (!stopped && response.ok && validManualControl(value)) {
          setManual(value);
          setClock(Date.now() / 1000);
        }
      } catch {
        // Keep the last reading; the banner hides once it is a minute old (darkbloomOff).
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), READ_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [active]);

  const result = startResult(manual, sentId);
  const off = darkbloomOff(manual, clock);
  // Our Start finished: its answer stays until Darkbloom reads as running (then the banner goes).
  // (startWorking: a Start that a later command replaced, or that never arrived, stops counting.)
  const working = sending || startWorking(manual, sentId, sentAt, clock);
  if (!off && !working) return null;
  if (!off && result?.status === 'completed') return null;

  const blocker = working ? null : startBlocker(manual);
  const failed =
    result && !['working', 'completed'].includes(result.status)
      ? result.detail
      : '';

  async function start() {
    if (pending.current || !manual) return;
    pending.current = true;
    setSending(true);
    setSaid('');
    const requestId = crypto.randomUUID();
    try {
      const response = await fetch('/api/model-control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'manual-model',
        },
        body: JSON.stringify(startRequest(manual, requestId)),
      });
      const value: unknown = await response.json().catch(() => null);
      if (response.ok) {
        setSentId(requestId);
        setSentAt(Date.now() / 1000);
        if (validManualControl(value)) {
          setManual(value);
          setClock(Date.now() / 1000);
        }
      } else {
        const error =
          value && typeof value === 'object' && 'error' in value
            ? String((value as { error: unknown }).error)
            : '';
        setSaid(error || 'Darkbloom didn’t start. Try again in a moment.');
      }
    } catch {
      setSentId(requestId);
      setSentAt(Date.now() / 1000);
      setSaid(START_LOST);
    } finally {
      pending.current = false;
      setSending(false);
    }
  }

  const line =
    said ||
    failed ||
    (working
      ? 'Starting Darkbloom. Models take a few minutes to load before paid work.'
      : (blocker ?? START_NOTE));

  return (
    <section
      className="notice darkbloom-signin darkbloom-off"
      aria-label="Darkbloom is off"
      aria-live="polite"
    >
      <strong className="darkbloom-signin-title">{OFF_TITLE}</strong>
      <div className="darkbloom-signin-actions">
        <button
          type="button"
          className="darkbloom-signin-button primary"
          disabled={working || !!blocker}
          onClick={() => void start()}
        >
          <Power size={15} aria-hidden="true" />
          {working ? STARTING_LABEL : START_LABEL}
        </button>
        <small>{line}</small>
      </div>
    </section>
  );
}
