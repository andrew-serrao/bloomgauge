// Beta 59 Manual (Andrew, Oct 8): pick as many models as you like from one menu; a warning
// when they don't all fit in memory (never a block: Darkbloom loads what fits and the rest
// on demand). Since the Oct 10 decisions this is the Manual PREVIEW: ticking models, Run for
// and Then only change the page; the one Confirm (optimizer-control.tsx, native/mode_confirm.py)
// sends them. Each row shows ≈ $/h (GET /api/model-insights); 2+ ticked: one estimate for the
// set, never the sum, with the "less work" note.
import { LoaderCircle, TriangleAlert } from 'lucide-react';
import type { ManualControl } from '@/lib/manual-control';
import {
  setMemory,
  setMemoryLine,
  setMemoryWarnings,
} from '@/lib/manual-set-memory';
import {
  SET_NOTE,
  estimateText,
  type Preview,
  type Then,
} from '@/lib/mode-confirm';
import { pairLine } from '@/lib/macs-like-yours';
import { distinctLabels } from '@/lib/model-label';
import { useNetworkView } from './macs-like-yours';
import { RunForChoices, useModelEstimates } from './mode-confirm-bar';
import { money } from './shared';
import { ModelSourceTag } from './source-tag';

const gb = (v: number) => `${Math.round(v)} GB`;
/** Darkbloom usually sends less work to a Mac with several models (BK Strategy Lab, Oct 1–3: about
 * a third of the Gemma work per hour, about half the pay), and Andrew's 24-h pair test missed base
 * reward far more often (BK Guardian, Oct 10). Since Oct 13 the set's estimate note says it
 * (SET_NOTE); kept for the Guide and older references. */
export const SEVERAL_MODELS_NOTE =
  'Darkbloom usually sends less work, and pays base reward less often, to a Mac running several models.';
const strings = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];

/** The models Darkbloom advertises now (the snapshot's servingModels), else the current one.
 * None while Darkbloom is stopped: its last daemon-state still lists what it served, so a stopped
 * Mac showed both models of a pair ticked and "Serving", and every failed Start ticked them again
 * (Nov 7, Gemma 4 26B 8-bit + Qwen 3.6 35B A3B on an M4 Max 64 GB). */
export function servingSet(state: ManualControl | null): string[] {
  if (state?.providerControl?.status === 'stopped') return [];
  const listed = strings(
    (state as { servingModels?: unknown } | null)?.servingModels,
  );
  return listed.length
    ? listed
    : state?.currentModel
      ? [state.currentModel]
      : [];
}

/** True while a pick can't be taken (a switch, a queued pick, a command running). */
export function manualBusy(state: ManualControl | null): boolean {
  const result = state?.selectionResult;
  return (
    !!state &&
    (state.switching ||
      !!state.providerControl.operationPending ||
      (!!result && ['queued', 'working'].includes(result.status)))
  );
}

export function ManualModelsMenu({
  state,
  preview,
  onPreview,
  thenBlocked = {},
}: {
  /** GET /api/model-control (read by optimizer-control.tsx). */
  state: ManualControl | null;
  preview: Preview;
  onPreview: (p: Preview) => void;
  /** "Then" choices that can't work here (lib/mode-confirm thenUnavailable). */
  thenBlocked?: Partial<Record<Then, string>>;
}) {
  const rows = (state?.models ?? []).filter(
    (m) => m.downloaded !== false && !m.retired,
  );
  const estimates = useModelEstimates(rows.map((m) => m.id));
  // Two builds that would read the same keep their quantization ("Gemma 4 26B QAT 4-bit").
  const label = distinctLabels(
    rows.map((m) => m.id),
    (id) => rows.find((m) => m.id === id)?.name ?? id,
  );
  const network = useNetworkView(preview.picks.length >= 2);
  if (!state) return <p className="footnote">Loading models…</p>;
  const chosen = preview.picks;
  const serving = servingSet(state);
  const result = state.selectionResult;
  const working = manualBusy(state);
  // BloomGauge's own load budget, not catalog sizes (Oct 13: Nemotron needs 32.6 GB alone).
  const memory = setMemory(state.models, chosen);
  const warnings = setMemoryWarnings(memory);
  const n = chosen.length;
  const combined = estimateText(estimates, chosen);
  // What Macs like yours earned running this many models, with or without Gemma (public data).
  const pair = pairLine(
    network.data,
    chosen,
    (id) => rows.find((m) => m.id === id)?.name ?? id,
    money,
  );
  function toggle(id: string) {
    onPreview({
      ...preview,
      picks: chosen.includes(id)
        ? chosen.filter((m) => m !== id)
        : [...chosen, id],
    });
  }
  return (
    <div className="manual-picker open manual-models">
      <div className="manual-picker-panel">
        <fieldset className="manual-picker-rows" disabled={working}>
          <legend className="sr-only">Models to run</legend>
          {rows.map((m) => (
            <label
              key={m.id}
              className={`manual-picker-row${chosen.includes(m.id) ? ' selected' : ''}${m.available ? '' : ' unavailable'}`}
            >
              <input
                type="checkbox"
                checked={chosen.includes(m.id)}
                disabled={!m.available && !chosen.includes(m.id)}
                onChange={() => toggle(m.id)}
              />
              <span className="manual-picker-row-body">
                <span className="manual-picker-row-name">
                  <strong>{label(m.id)}</strong>
                  {serving.includes(m.id) && (
                    <span className="manual-picker-badge serving">Serving</span>
                  )}
                </span>
                <small>
                  {m.available
                    ? m.memoryGB != null
                      ? gb(m.memoryGB)
                      : 'Size unknown'
                    : m.reason || 'Unavailable'}
                </small>
              </span>
              {m.available && estimates.values && (
                <span className="model-estimate">
                  {estimateText(estimates, [m.id])}
                  <ModelSourceTag
                    source={estimates.sources?.get(m.id)}
                    title={`${label(m.id)} · ${estimateText(estimates, [m.id])}`}
                  />
                </span>
              )}
            </label>
          ))}
        </fieldset>
        <p className="manual-picker-note manual-set-sum" role="status">
          <span>{setMemoryLine(n, memory)}</span>
          {combined && <span>{combined}</span>}
        </p>
        {n >= 2 && <p className="manual-picker-note">{SET_NOTE}</p>}
        {pair && <p className="manual-picker-note">{pair}</p>}
        {warnings.map((w) => (
          <p key={w} className="notice warning" role="alert">
            <TriangleAlert size={15} /> {w}
          </p>
        ))}
        {result &&
          result.status !== 'completed' &&
          result.status !== 'unchanged' && (
            <p className="footnote" role="status">
              {working && <LoaderCircle size={13} className="spin" />}{' '}
              {result.detail}
            </p>
          )}
        <RunForChoices
          preview={preview}
          onPreview={onPreview}
          disabled={working}
          unavailable={thenBlocked}
        />
      </div>
    </div>
  );
}
