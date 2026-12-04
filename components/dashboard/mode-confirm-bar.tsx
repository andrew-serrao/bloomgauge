'use client';
// Beta 59 Control › Now (Andrew, Oct 10; the approved phone mock work/beta59/mock/
// modes-59-mock2.html): the Confirm bar, the Manager's two choices, Manual's "Run for" / "Then"
// and the ≈ $/h estimates. Everything here is page state and GETs; the one POST is Confirm's,
// sent by optimizer-control.tsx.
import { useEffect, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import { readModelInsights } from '@/lib/model-insights';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  PICK_LINE,
  RECOMMENDED,
  RECOMMENDED_LINE,
  RUN_FOR_CHOICES,
  THEN_CHOICES,
  TIMED_ONE_MODEL,
  NO_ESTIMATES,
  estimateText,
  estimatesFailed,
  estimatesRead,
  estimateSourceText,
  homeChoices,
  type EstimateState,
  timedAllowed,
  type ConfirmLine,
  type Preview,
  type Then,
} from '@/lib/mode-confirm';
import { useScreenActive } from './app-navigation';
import './mode-confirm.css';

/** ≈ $/h per model from GET /api/model-insights (read-only, 8-hour horizon; once a minute while
 * the screen shows). null until the first answer; a model's null: not enough data. */
export function useModelEstimates(ids: readonly string[]) {
  const visible = usePageVisible(),
    active = useScreenActive();
  const key = JSON.stringify([...new Set(ids)].sort().slice(0, 32));
  const [estimates, setEstimates] = useState<EstimateState>(NO_ESTIMATES);
  useEffect(() => {
    const models: string[] = JSON.parse(key);
    if (!active || !visible || !models.length) return;
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      timeoutMs: 20000,
      load: async (signal) => {
        const params = new URLSearchParams({ timezone });
        for (const id of models) params.append('model', id);
        const response = await fetch(`/api/model-insights?${params}`, {
          cache: 'no-store',
          signal,
        });
        if (!response.ok) throw new Error('Estimates unavailable.');
        return readModelInsights(await response.json(), timezone, models);
      },
      onValue: (value) => setEstimates(estimatesRead(value.models)),
      // A failed read drops what was shown: "estimate unavailable", never a stale figure.
      onError: () => setEstimates(estimatesFailed()),
    });
  }, [key, active, visible]);
  return estimates;
}

/** What Confirm will do, with Cancel and Confirm (Andrew: "the Confirm button says what
 * happens"). Nothing until a preview changes something. */
export function ConfirmBar({
  line,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  line: ConfirmLine;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  if (!line) return null;
  return (
    <div
      className="mode-confirm-bar"
      role="group"
      aria-label="Confirm the change"
    >
      <p role="status">{line.text}</p>
      {line.note && <p className="mode-confirm-note">{line.note}</p>}
      {error && (
        <p className="notice warning" role="alert">
          {error}
        </p>
      )}
      <div className="mode-confirm-buttons">
        <Button variant="outline" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
        <Button disabled={busy || !line.ready} onClick={onConfirm}>
          {busy ? (
            <>
              <LoaderCircle size={14} className="spin" /> Confirming…
            </>
          ) : (
            'Confirm'
          )}
        </Button>
      </div>
    </div>
  );
}

/** Manual's "Run for" and, when timed, "Then" (Andrew's interview answer 2). One model only in
 * 59 (sets: 1.60). */
export function RunForChoices({
  preview,
  onPreview,
  disabled = false,
  unavailable = {},
}: {
  preview: Preview;
  onPreview: (p: Preview) => void;
  disabled?: boolean;
  /** "Then" choices that can't work here, with why (lib/mode-confirm thenUnavailable). */
  unavailable?: Partial<Record<Then, string>>;
}) {
  const one = timedAllowed(preview.picks);
  const runFor = one ? preview.runFor : 0;
  return (
    <div className="mode-choices">
      <div className="mode-field">
        <span className="mode-field-label">Run for</span>
        <div className="mode-chips" role="group" aria-label="Run for">
          {RUN_FOR_CHOICES.map((c) => (
            <button
              key={c.value}
              type="button"
              className="mode-chip"
              aria-pressed={runFor === c.value}
              disabled={disabled || (!one && c.value !== 0)}
              onClick={() => onPreview({ ...preview, runFor: c.value })}
            >
              {c.label}
            </button>
          ))}
        </div>
        {!one && preview.picks.length > 1 && (
          <small className="mode-field-sub">{TIMED_ONE_MODEL}</small>
        )}
      </div>
      {runFor !== 0 && (
        <div className="mode-field">
          <span className="mode-field-label">Then</span>
          <div className="mode-chips" role="group" aria-label="Then">
            {THEN_CHOICES.map((c) => (
              <button
                key={c.value}
                type="button"
                className="mode-chip"
                aria-pressed={preview.then === c.value}
                disabled={disabled || !!unavailable[c.value]}
                title={unavailable[c.value]}
                onClick={() => onPreview({ ...preview, then: c.value })}
              >
                {c.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

type Choice = { id: string; name: string; available: boolean };

/** The Manager's one choice (Andrew, Oct 29: "Recommended" or a model you pick, nothing else):
 * Recommended (the Manager runs the model recommended now and moves only when another pays
 * clearly more for 15 min), or a model you pick (kept running, never switched away from). */
export function ManagerChoices({
  models,
  pool,
  home,
  preview,
  onPreview,
  disabled = false,
}: {
  models: readonly Choice[];
  /** The Manager's saved models (control status `selected`): a pick offers only these. */
  pool: readonly string[];
  /** The model the Manager runs now. */
  home: string | null;
  /** The model recommended now, if any. Not shown here: the Manager card names the model it runs
   * and the next move (Oct 30: this row named GPT-OSS 20B while the card ran Qwen 3.5 35B). */
  recommended?: string | null;
  preview: Preview;
  onPreview: (p: Preview) => void;
  disabled?: boolean;
}) {
  const runs = homeChoices(models, pool, home);
  const ids = runs.map((m) => m.id);
  const estimates = useModelEstimates(ids);
  const est = (id: string) =>
    estimates.values
      ? ` · ${estimateText(estimates, [id])}${estimateSourceText(estimates, id) ? ` · ${estimateSourceText(estimates, id)}` : ''}`
      : '';
  const picking = !!preview.run && preview.run !== RECOMMENDED;
  // "A model you pick" starts on what runs now (else the first model it can run).
  const firstPick =
    runs.find((m) => m.id === home && m.available)?.id ??
    runs.find((m) => m.available)?.id ??
    '';
  return (
    <div className="mode-choices manager-choices">
      <div className="mode-field">
        <p className="mode-field-label" id="manager-run">
          The Manager runs
        </p>
        <div
          className="manager-run-options"
          role="radiogroup"
          aria-labelledby="manager-run"
        >
          <button
            type="button"
            role="radio"
            aria-checked={!picking}
            disabled={disabled}
            onClick={() => onPreview({ ...preview, run: RECOMMENDED })}
          >
            <span className="manager-run-dot" aria-hidden="true" />
            <span>
              <strong>Recommended</strong>
              <small>{RECOMMENDED_LINE}</small>
            </span>
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={picking}
            disabled={disabled || !firstPick}
            onClick={() => !picking && onPreview({ ...preview, run: firstPick })}
          >
            <span className="manager-run-dot" aria-hidden="true" />
            <span>
              <strong>A model you pick</strong>
              <small>{PICK_LINE}</small>
            </span>
          </button>
        </div>
        {picking && (
          <select
            aria-label="Your model"
            value={preview.run}
            disabled={disabled}
            onChange={(e) => onPreview({ ...preview, run: e.target.value })}
          >
            {runs.map((m) => (
              <option key={m.id} value={m.id} disabled={!m.available}>
                {m.name}
                {est(m.id)}
              </option>
            ))}
          </select>
        )}
        {picking && estimates.failed && (
          <small className="mode-field-sub">Estimate unavailable.</small>
        )}
      </div>
    </div>
  );
}
