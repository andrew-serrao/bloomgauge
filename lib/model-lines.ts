// The Pulse meter's per-model lines (59, Andrew Oct 10: a pair whose second model couldn't load
// showed blank readings). One short line per selected model: loaded, or not and why, with
// Darkbloom's own GB numbers when it refused for memory. Shown for 2+ selected models, or when
// any model is not loaded, plus "Not checked yet · Re-check" while the warm-up check hasn't passed
// (native/model_readiness.py: tracking.perModel and tracking.verify).
import { modelLabel } from './model-label';
import { clockText } from './switch-readout';

export type ModelLine = {
  model: string;
  name: string;
  loaded: boolean;
  text: string;
  /** The switch readout's own line for the model it reports on (1.61 G3). */
  lead?: boolean;
  /** No answer yet: drawn neutral. */
  checking?: boolean;
  /** Loading in a switch that is running: drawn purple. */
  working?: boolean;
};
export type ModelLinesView = { lines: ModelLine[]; recheck: boolean };

/** With a switch readout (1.61 G3) a memory number is shown only when it comes from the
 * current attempt, and then with its time: `since` is when that attempt began (epoch
 * seconds; null: any timed number counts) and a line's own `at` is when Darkbloom said it.
 * A number with no time is never shown. */
export type CurrentAttempt = { since: number | null; timeZone?: string };
/** What the readout adds to the lines: its own line for the model it reports on, and
 * which attempt is the current one. */
export type ReadoutLines = {
  lead: Pick<
    ModelLine,
    'model' | 'name' | 'loaded' | 'text' | 'checking' | 'working'
  > | null;
  attempt: CurrentAttempt;
};

const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : {};
const gb = (v: unknown) =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null;
const one = (n: number) => `${n.toFixed(1)} GB`;

export function lineText(
  line: Record<string, unknown>,
  attempt?: CurrentAttempt,
): string {
  if (line.loaded === true) return 'Loaded';
  const need = gb(line.needGB);
  const free = gb(line.freeGB);
  switch (line.reason) {
    case 'memory': {
      if (need == null || free == null) return 'Not loaded · not enough memory';
      const numbers = `needs ${one(need)}, ${one(free)} free`;
      if (!attempt) return `Not loaded · ${numbers}`;
      const at = typeof line.at === 'number' ? line.at : NaN;
      return Number.isFinite(at) &&
        (attempt.since == null || at >= attempt.since)
        ? `Not loaded · ${numbers} (${clockText(at, true, attempt.timeZone)})`
        : 'Not loaded · not enough memory';
    }
    case 'loading':
      return 'Loading';
    case 'error':
      return 'Not loaded · load failed';
    default:
      return 'Not loaded';
  }
}

/** `tracking`: the snapshot's provider.tracking, or /api/model-control `readings`.
 * `readout`: while a fresh switch readout exists, its own line leads (always shown) and a
 * memory number needs the current attempt's time (see CurrentAttempt). */
export function modelLines(
  tracking: unknown,
  name: (id: string) => string = modelLabel,
  readout: ReadoutLines | null = null,
): ModelLinesView {
  const t = obj(tracking);
  const rows = Array.isArray(t.perModel) ? t.perModel.map(obj) : [];
  const lines = rows
    .filter((r) => typeof r.model === 'string' && r.model)
    .map((r) => ({
      model: r.model as string,
      name: name(r.model as string),
      loaded: r.loaded === true,
      text: lineText(r, readout?.attempt),
    }));
  const recheck = t.verify === 'unchecked' && lines.length > 0;
  if (readout?.lead) {
    const lead = readout.lead;
    return {
      lines: [
        { ...lead, lead: true },
        ...lines.filter((l) => l.model !== lead.model),
      ],
      recheck,
    };
  }
  const shown = lines.length >= 2 || lines.some((l) => !l.loaded);
  return { lines: shown ? lines : [], recheck };
}
