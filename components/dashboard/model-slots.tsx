'use client';
import { useEffect, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import {
  MODEL_SLOTS_ACTION,
  MODEL_SLOTS_PATH,
  RESET_LABEL,
  RESET_SLOTS,
  RESET_TITLE,
  RESTART_TEXT,
  RESTART_TITLE,
  SLOTS_NOTE,
  SLOTS_TITLE,
  autopilotText,
  cancelRequest,
  choiceBlocker,
  choiceWarnings,
  confirmLabel,
  confirmText,
  confirmTitle,
  initialChoice,
  readModelSlots,
  restartNeededText,
  restartRequest,
  showSlots,
  slotsBusy,
  slotsChoices,
  slotsRequest,
  slotsSummary,
  suggestionText,
  type ModelSlotsView,
  type SlotsRequest,
} from '@/lib/model-slots';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { FoldRow } from './std-rows';

const UNCONFIRMED =
  'Not confirmed. Check the setting before trying again.';

/** Which confirmation is open: a new number, Autopilot's reset, or a restart for a number
 * already saved. */
type Asking = 'set' | 'reset' | 'restart' | null;

/** Control › Now, the Models card: "Models held at once", Darkbloom's max_model_slots
 * (native/model_slots.py). Shown with three or more selected models (or two held one at a
 * time), and read-only with "Reset to 3" under Darkbloom Autopilot. Nothing is sent until the
 * person confirms; Cancel in a confirmation sends nothing, and Cancel while a change waits stops
 * it before anything is written. */
export function ModelSlots() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<ModelSlotsView | null>(null);
  const [choice, setChoice] = useState<number | null>(null);
  const [asking, setAsking] = useState<Asking>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const busy = slotsBusy(view);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: busy ? 2000 : 15000,
      load: async (signal) => {
        const response = await fetch(MODEL_SLOTS_PATH, {
          cache: 'no-store',
          signal,
        });
        if (!response.ok) throw new Error(UNCONFIRMED);
        return readModelSlots(await response.json());
      },
      onValue: (value) => {
        if (value) setView(value);
      },
      onError: () => {}, // the model controls above report a lost connection
    });
  }, [active, visible, busy]);

  async function send(request: SlotsRequest) {
    if (sending) return;
    setSending(true);
    setError('');
    try {
      const response = await fetch(MODEL_SLOTS_PATH, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': MODEL_SLOTS_ACTION,
        },
        body: JSON.stringify(request),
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
      const next = readModelSlots(value);
      if (next) setView(next);
    } catch (e) {
      setError(
        e instanceof Error && !['AbortError', 'TimeoutError'].includes(e.name)
          ? e.message
          : 'Interrupted · checking…',
      );
    } finally {
      setSending(false);
      setAsking(null);
    }
  }

  if (!view || !showSlots(view)) return null;
  const autopilot = view.mode === 'autopilot';
  // Until the person picks a number, the choice is the suggestion.
  const chosen = autopilot ? RESET_SLOTS : (choice ?? initialChoice(view));
  const blocked = view.available ? choiceBlocker(view, chosen) : '';
  const locked = sending || busy || !view.available;
  const result = view.result;
  const warnings = autopilot ? [] : choiceWarnings(view, chosen);
  const restart = view.restartNeeded && !busy;
  // Something waits on the person (a restart, a confirmation, a result, an error): open.
  const shown = open || restart || !!asking || !!result || !!error;
  return (
    // A fold-out row in the Models card (1.62 polish): the setting is rare detail.
    <FoldRow
      className="model-slots"
      open={shown}
      onToggle={setOpen}
      label={SLOTS_TITLE}
      line={autopilot ? autopilotText(view) : slotsSummary(view)}
    >
      {view.mode === 'choose' && (
        <>
          {/* The honest note (Andrew, Oct 8: fewer words), said once the row opens. */}
          <p>{SLOTS_NOTE}</p>
          <fieldset
            className="manual-trial-hours model-slots-choices"
            disabled={locked}
          >
            <legend className="sr-only">{SLOTS_TITLE}</legend>
            {slotsChoices(view).map((n) => (
              <button
                key={n}
                type="button"
                aria-pressed={chosen === n}
                className={chosen === n ? 'selected' : undefined}
                onClick={() => {
                  setChoice(n);
                  setAsking(null);
                  setError('');
                }}
              >
                {n}
                {n === view.current ? ' (now)' : ''}
              </button>
            ))}
          </fieldset>
          <p className="small muted">{suggestionText(view)}</p>
          {warnings.map((w) => (
            <p key={w} className="footnote manual-blocker">
              {w}
            </p>
          ))}
        </>
      )}
      {restart && (
        <div className="notice provider-confirm">
          <p>{restartNeededText(view)}</p>
          {asking !== 'restart' && (
            <div className="provider-actions">
              <Button
                variant="outline"
                disabled={sending || !!view.blocker}
                onClick={() => setAsking('restart')}
              >
                Restart Darkbloom
              </Button>
            </div>
          )}
        </div>
      )}
      {blocked && !asking && (
        <output className="footnote model-slots-line">{blocked}</output>
      )}
      {!asking && view.mode === 'choose' && chosen !== view.current && (
        <div className="provider-actions">
          <Button
            variant="outline"
            disabled={locked || !!blocked}
            onClick={() => setAsking('set')}
          >
            Hold up to {chosen}
          </Button>
        </div>
      )}
      {!asking && autopilot && view.canReset && (
        <div className="provider-actions">
          <Button
            variant="outline"
            disabled={locked || !!blocked}
            onClick={() => setAsking('reset')}
          >
            {RESET_LABEL}
          </Button>
        </div>
      )}
      {asking && (
        <div
          className="notice provider-confirm"
          role="group"
          aria-label={`Confirm ${SLOTS_TITLE.toLowerCase()}`}
        >
          <strong>
            {asking === 'restart'
              ? RESTART_TITLE
              : asking === 'reset'
                ? RESET_TITLE
                : confirmTitle(chosen)}
          </strong>
          <p>{asking === 'restart' ? RESTART_TEXT : confirmText(view)}</p>
          <div className="provider-actions">
            <Button
              variant="outline"
              disabled={sending || busy}
              onClick={() =>
                void send(
                  asking === 'restart'
                    ? restartRequest(view, crypto.randomUUID())
                    : slotsRequest(view, chosen, crypto.randomUUID()),
                )
              }
            >
              {sending && <LoaderCircle className="spin" />}
              {asking === 'restart' ? 'Restart Darkbloom' : confirmLabel(view)}
            </Button>
            <Button
              variant="ghost"
              disabled={sending}
              onClick={() => setAsking(null)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {result && (
        <output className="notice model-slots-line" aria-live="polite">
          {busy && (
            <LoaderCircle size={16} className="spin" aria-hidden="true" />
          )}{' '}
          {result.detail}
        </output>
      )}
      {busy && view.canCancel && result && (
        <div className="provider-actions">
          <Button
            variant="outline"
            disabled={sending}
            onClick={() => void send(cancelRequest(result.id))}
          >
            Cancel change
          </Button>
        </div>
      )}
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
    </FoldRow>
  );
}
