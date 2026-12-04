// The accuracy card (Manager screen): how often BloomGauge's own estimates were right for Macs
// like this one, from /api/accuracy (native/shared_pay.py accuracy, scored nightly by the
// service from shared data). Shown as "N in 10", never as ±%, with the evidence behind it.

export type AccuracyPick = {
  hit: number;
  stay: number;
  lost: number;
  best: number;
  macs: number;
  hours: number;
};
export type AccuracyRange = { held: number; macs: number; hours: number };
export type AccuracyStatus = {
  cell: string | null;
  score: {
    scope: 'type' | 'chip' | null;
    name: string | null;
    since: number;
    until: number;
    pick: AccuracyPick | null;
    range: AccuracyRange | null;
  } | null;
};

/** The goal for "pay landed in the range shown": the range is drawn to hold 8 hours in 10. */
export const RANGE_GOAL = 8;
/** Scored hours for each evidence bar (0 to 4 lit). */
const EVIDENCE_HOURS = [40, 50, 150, 300];

const fin = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const share = (v: unknown) => fin(v) && v >= 0 && v <= 1;

export function validAccuracy(v: unknown): v is AccuracyStatus {
  if (!v || typeof v !== 'object') return false;
  const { cell, score } = v as AccuracyStatus;
  if (cell !== null && typeof cell !== 'string') return false;
  if (score === null) return true;
  if (!score || typeof score !== 'object') return false;
  if (!fin(score.since) || !fin(score.until)) return false;
  const { pick, range } = score;
  if (
    pick !== null &&
    !(
      pick &&
      share(pick.hit) &&
      share(pick.stay) &&
      fin(pick.lost) &&
      fin(pick.best) &&
      fin(pick.macs) &&
      fin(pick.hours)
    )
  )
    return false;
  if (
    range !== null &&
    !(range && share(range.held) && fin(range.macs) && fin(range.hours))
  )
    return false;
  return true;
}

/** A share as whole tenths, 0 to 10: "6 in 10". Under 1 never shows as 10 in 10. */
export const inTen = (v: number) =>
  Math.min(Math.round(v * 10), v < 1 ? 9 : 10);

/** 'M5 Pro|48' as 'M5 Pro 48 GB'. */
export const typeLabel = (cell: string) => {
  const [chip, memory] = cell.split('|');
  return memory ? `${chip} ${memory} GB` : chip;
};

export type AccuracyView =
  | { kind: 'loading' | 'no-file' }
  | { kind: 'thin'; pill: string }
  | {
      kind: 'scored';
      pill: string;
      pick: AccuracyPick | null;
      range: AccuracyRange | null;
      macs: number;
      hours: number;
      days: number;
      who: string;
      bars: number;
    };

export function accuracyView(s: AccuracyStatus | null): AccuracyView {
  if (!s) return { kind: 'loading' };
  if (!s.cell || !s.score) return { kind: 'no-file' };
  const { scope, name, pick, range, since, until } = s.score;
  if (!scope || !name || (!pick && !range))
    return { kind: 'thin', pill: typeLabel(s.cell) };
  const macs = Math.max(pick?.macs ?? 0, range?.macs ?? 0);
  const hours = Math.max(pick?.hours ?? 0, range?.hours ?? 0);
  return {
    kind: 'scored',
    // A chip's score stands in when this exact type has too few Macs to score alone.
    pill: scope === 'type' ? typeLabel(name) : `${name} Macs`,
    pick,
    range,
    macs,
    hours,
    days: Math.max(1, Math.round((until - since) / 86400)),
    who: scope === 'type' ? 'Macs like yours' : `${name} Macs, any memory`,
    bars: EVIDENCE_HOURS.filter((h) => hours >= h).length,
  };
}
