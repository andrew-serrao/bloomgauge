'use client';
import { firstWeekView } from '@/lib/first-week';
import { hideFirstWeek, useFirstWeekHidden } from '@/lib/first-week-store';
import { readPulseRuler } from '@/lib/pulse-ruler';
import { useDailyCounts } from './daily-earnings';
import { FirstWeekPanel } from './first-week-panel';

/**
 * The first-week card on Overview (lib/first-week.ts), under the Pulse: what is still learning
 * on a new Mac and how long it has to go, on days 1 to 8 of its recorded history. It reads what
 * the Pulse and the calendar already hold (the collector's ruler and the shared 30-day daily
 * reading) and sends nothing. "Hide" is kept in this browser (lib/first-week-store.ts). It is
 * not an attention card: it does not wait for, or hold back, the one-time cards.
 */
export function FirstWeekCard({
  active,
  connected,
  settingUp,
  ruler,
  now,
}: {
  /** Overview is the screen on show. */
  active: boolean;
  /** Fresh readings are coming in. */
  connected: boolean;
  /** Darkbloom's setup card is on screen: the Mac is still getting ready. */
  settingUp: boolean;
  /** pulse.ruler as the collector sends it. */
  ruler: unknown;
  /** The clock in seconds; the real one when left out. */
  now?: number;
}) {
  const hidden = useFirstWeekHidden();
  const wanted = active && connected && !settingUp && !hidden;
  const counts = useDailyCounts(wanted);
  if (!wanted) return null;
  // Its first snapshot after a launch holds zero hours, so the hours count only once the
  // collector has read the ruler (the Pulse chips wait for the same sign).
  const reading = readPulseRuler(ruler);
  const view = firstWeekView({
    historyStart: counts?.historyStart,
    completeDays: counts?.completeDays,
    hours: reading?.gemma != null ? reading.hours : null,
    now: now ?? Date.now() / 1000,
  });
  return view ? <FirstWeekPanel view={view} onHide={hideFirstWeek} /> : null;
}
