'use client';
import { useState } from 'react';
import { modelLines } from '@/lib/model-lines';
import { useReadoutReading } from '@/lib/switch-readout-store';
import { attemptSince, readoutModelLine } from '@/lib/switch-readout-view';
import { shortModel } from './shared';
import './switch-readout.css';

const CONTROL = '/api/optimizer/control';

/** The Pulse meter's per-model lines (59): each selected model, loaded or not and why, and
 * "Not checked yet · Re-check" while the warm-up check hasn't passed. `tracking`: the snapshot's
 * provider.tracking, or /api/model-control `readings`. `serving`: the models the serving row
 * above already names (pass 2): their plain "Loaded" line would say it twice, so it is left
 * out; a model that isn't loaded, or is still loading, keeps its line. */
export function ModelLines({
  tracking,
  serving = [],
}: {
  tracking?: unknown;
  serving?: readonly string[];
}) {
  // 1.61: while the collector sends a switch readout, its own line leads and a memory
  // number shows only from the current attempt, with its time (lib/model-lines.ts).
  const readout = useReadoutReading()?.readout;
  const view = modelLines(
    tracking,
    shortModel,
    readout
      ? {
          lead: readoutModelLine(readout, { name: shortModel }),
          attempt: { since: attemptSince(readout) },
        }
      : null,
  );
  const [state, setState] = useState<'idle' | 'sending' | 'sent' | 'failed'>(
    'idle',
  );
  const lines = view.lines.filter(
    (line) =>
      !(line.loaded && line.text === 'Loaded' && serving.includes(line.model)),
  );
  if (!lines.length && !view.recheck) return null;
  async function recheck() {
    setState('sending');
    try {
      const response = await fetch(CONTROL, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify({ action: 'recheck-warmup' }),
      });
      setState(response.ok ? 'sent' : 'failed');
      // The engine takes one Re-check a minute: offer it again after that.
      if (response.ok) setTimeout(() => setState('idle'), 60000);
    } catch {
      setState('failed');
    }
  }
  return (
    <ul className="model-lines" aria-label="Models">
      {lines.map((line) => (
        <li
          key={line.model}
          className={
            line.checking
              ? 'idle'
              : line.working
                ? 'working'
                : line.loaded
                  ? 'loaded'
                  : 'not-loaded'
          }
        >
          <strong>{line.name}</strong>
          {line.lead ? ' · ' : ' '}
          {line.text}
        </li>
      ))}
      {view.recheck && (
        <li className="not-loaded">
          Not checked yet ·{' '}
          <button
            type="button"
            className="text-link"
            disabled={state === 'sending' || state === 'sent'}
            onClick={recheck}
          >
            {state === 'sending' || state === 'sent'
              ? 'Checking…'
              : state === 'failed'
                ? 'Re-check (try again)'
                : 'Re-check'}
          </button>
        </li>
      )}
    </ul>
  );
}
