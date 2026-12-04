// What the Pulse says about where its word comes from and when it becomes this Mac's own
// (user enablement, Oct 16: "say where a number comes from and when it becomes yours"). Today
// the word moves from Macs like yours to this Mac's own scale at 24 warm hours without a
// sound; these chips say so while it is learning and are gone once the Mac has its own scale.
// Nothing here reads or sends anything: it only words what the Pulse already holds.
import { PULSE_SETTLE_SECONDS } from './earnings-pulse';
import { MAC_REFERENCE_MIN_HOURS } from './pay-zones';
import type { PulseRuler } from './pulse-ruler';

export type PulseChip = {
  id: 'rating' | 'source' | 'scale';
  text: string;
  /** borrowed: the amber of every starting estimate; own: this Mac's data; count: a countdown. */
  kind: 'borrowed' | 'own' | 'count';
};

/** Minutes of warm time before the word settles: the 30-minute and 1-hour windows rate only
 * after PULSE_SETTLE_SECONDS, so the count is what is left of that. Always 1 to 10. */
export function ratingMinutes(warmSeconds: number | null | undefined): number {
  const seconds =
    typeof warmSeconds === 'number' && Number.isFinite(warmSeconds)
      ? Math.max(0, warmSeconds)
      : 0;
  return Math.min(
    PULSE_SETTLE_SECONDS / 60,
    Math.max(1, Math.ceil((PULSE_SETTLE_SECONDS - seconds) / 60)),
  );
}

/** Warm hours still missing before the meter reads this Mac's own scale, or null when the Mac
 * already has the hours. These are clock hours with enough warm time (collector.mac_reference),
 * so on a Mac that is warm only part of the day it takes longer than that many hours. */
export function scaleHours(hours: number | null | undefined): number | null {
  if (typeof hours !== 'number' || !Number.isFinite(hours)) return null;
  const missing = MAC_REFERENCE_MIN_HOURS - Math.max(0, Math.floor(hours));
  return missing >= 1 ? missing : null;
}

/**
 * The chips under the Pulse's word, in the order they matter:
 * - "Rating in 9 min" while the window is too short to rate (live, not settled).
 * - "Macs like yours" / "Your Mac" beside a rating that is not this Mac's own scale yet.
 * - "Your scale in 21 warm h" until the Mac has the hours for its own scale.
 * None once the Mac has its own scale and a settled window. `known` says the collector has
 * read the ruler at least once (its first snapshot after a launch holds zero hours, which on a
 * long-running Mac would be wrong for a few seconds), `live` that a reading is on the meter.
 */
export function pulseLearning({
  ruler,
  known,
  live,
  settled,
  warmSeconds,
  rated,
}: {
  ruler: Pick<PulseRuler, 'source' | 'hours'>;
  known: boolean;
  live: boolean;
  settled: boolean;
  warmSeconds: number | null | undefined;
  /** The word is a rating (Quiet to On fire), not a state. */
  rated: boolean;
}): PulseChip[] {
  if (!live) return [];
  const chips: PulseChip[] = [];
  if (!settled)
    chips.push({
      id: 'rating',
      text: `Rating in ${ratingMinutes(warmSeconds)} min`,
      kind: 'count',
    });
  // Fixed levels (the owner's, or the suggestion for this Mac's type) are not learned.
  if (
    !known ||
    ruler.source === 'mac' ||
    ruler.source === 'mine' ||
    ruler.source === 'unset'
  )
    return chips;
  if (rated && ruler.source === 'class')
    chips.push({ id: 'source', text: 'Macs like yours', kind: 'borrowed' });
  if (rated && ruler.source === 'gemma')
    chips.push({ id: 'source', text: 'Your Mac', kind: 'own' });
  const missing = scaleHours(ruler.hours);
  if (missing != null)
    chips.push({
      id: 'scale',
      text: `Your scale in ${missing} warm h`,
      kind: 'count',
    });
  return chips;
}
