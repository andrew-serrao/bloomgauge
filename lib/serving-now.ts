// Serving now: Darkbloom is working on a request this minute (native/serving_now.py, the
// snapshot's provider.servingNow). A long request pays only when it finishes, so a bare $0 or
// "no paid job for 18 min" read as stuck (benb, Oct 2). The words match serving_now.line;
// native/serving_now_words.json is the table both sides are tested against.

export type ServingNow = {
  /** 'exact': Darkbloom's own inference_active flag; 'proxy': its process busy on the GPU. */
  basis: 'exact' | 'proxy';
  /** When this request (or the last finished one, while work went on) began, epoch seconds. */
  since: number;
  model: string | null;
  gpuPercent: number | null;
  watts: number | null;
};

/** From here the words say how long ("for 18 min"); serving_now.LONG_SECONDS. */
export const SERVING_LONG_SECONDS = 5 * 60;
export const PAID_WHEN_DONE = 'paid when it finishes';

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

export function readServingNow(value: unknown): ServingNow | null {
  if (typeof value !== 'object' || value === null) return null;
  const v = value as Record<string, unknown>;
  if ((v.basis !== 'exact' && v.basis !== 'proxy') || !finite(v.since))
    return null;
  return {
    basis: v.basis,
    since: v.since,
    model: typeof v.model === 'string' && v.model ? v.model : null,
    gpuPercent: finite(v.gpuPercent) ? v.gpuPercent : null,
    watts: finite(v.watts) ? v.watts : null,
  };
}

/** '18 min', '1 h 5 min', '2 h': whole minutes so far, never rounded up. */
export function servingDuration(seconds: number): string {
  const m = Math.max(0, Math.floor(seconds / 60));
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60),
    rest = m % 60;
  return rest ? `${h} h ${rest} min` : `${h} h`;
}

/** 'Working on a request now', 'Working on a request for 18 min'; 'Likely working …' when only
 * the graphics chip says so. */
export function servingTitle(s: ServingNow, now: number): string {
  const seconds = Math.max(0, now - s.since);
  const span =
    seconds >= SERVING_LONG_SECONDS ? `for ${servingDuration(seconds)}` : 'now';
  return s.basis === 'proxy'
    ? `Likely working on a request ${span}`
    : `Working on a request ${span}`;
}

/** 'Working on a request for 18 min · paid when it finishes'. */
export function servingLine(s: ServingNow, now: number): string {
  return `${servingTitle(s, now)} · ${PAID_WHEN_DONE}`;
}

/** Why the line is shown, one sentence: what says so. */
export function servingBasis(s: ServingNow): string {
  if (s.basis === 'exact')
    return 'Darkbloom reports a request in progress on this Mac. It pays for a request when it finishes, so a long one shows nothing until then.';
  const gpu = s.gpuPercent != null ? ` (${Math.round(s.gpuPercent)}%` : '';
  const watts =
    gpu && s.watts != null ? `, ${Math.round(s.watts)} W)` : gpu ? ')' : '';
  return `Darkbloom is keeping this Mac’s graphics chip busy${gpu}${watts}, as it does while it runs a request. It pays for a request when it finishes.`;
}
