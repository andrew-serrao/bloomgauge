'use client';
import {
  dayOneText,
  dayOneView,
  metaText,
  rangeText,
  tickHeight,
} from '@/lib/day-one';
import { hideFirstWeek, useFirstWeekHidden } from '@/lib/first-week-store';
import { useDailyCounts } from './daily-earnings';
import { InfoTip } from './info-tip';
import { useNetworkViewRaw } from './use-network-view-raw';

/**
 * The day-one card on Overview (lib/day-one.ts), under the Pulse on days 1 to 8 of a new Mac's
 * recorded history: what Macs with this chip and memory are paid per hour on the model this Mac
 * serves, over the last week. It reads the network view the other cards already read and the
 * shared 30-day daily reading (for the first recorded day), and sends nothing. "Hide" is kept in
 * this browser (lib/first-week-store.ts). It is not an attention card: it does not wait for, or
 * hold back, the one-time cards, and it shows nothing without a range (fewer than 3 Macs, no
 * exact class, no list price, under 4 days).
 */
export function DayOneCard({
  active,
  connected,
  settingUp,
  now,
}: {
  /** Overview is the screen on show. */
  active: boolean;
  /** Fresh readings are coming in. */
  connected: boolean;
  /** Darkbloom's setup card is on screen: the Mac is still getting ready. */
  settingUp: boolean;
  /** The clock in seconds. */
  now: number;
}) {
  const hidden = useFirstWeekHidden();
  const wanted = active && connected && !settingUp && !hidden;
  const counts = useDailyCounts(wanted);
  const view = useNetworkViewRaw(wanted);
  if (!wanted) return null;
  const card = dayOneView({
    historyStart: counts?.historyStart,
    view,
    now,
  });
  if (!card) return null;
  return (
    <section
      className="day-one"
      data-rough={card.rough ? 'true' : 'false'}
      aria-label={dayOneText.title}
    >
      <div className="day-one-head">
        <strong>{dayOneText.title}</strong>
        {card.rough && <span className="day-one-tag">{dayOneText.rough}</span>}
        <InfoTip label={dayOneText.infoLabel} className="align-start">
          {dayOneText.info}
          {card.rough && ` ${dayOneText.roughInfo}`}
        </InfoTip>
        <button
          type="button"
          className="day-one-hide"
          aria-label={dayOneText.hideLabel}
          onClick={hideFirstWeek}
        >
          {dayOneText.hide}
        </button>
      </div>
      <div className="day-one-line">
        <span className="day-one-range">{rangeText(card.lo, card.hi)}</span>
        <span className="day-one-meta">{metaText(card)}</span>
        <span className="day-one-ticks" aria-hidden="true">
          {card.ticks.map((cents, i) => (
            <i
              key={i}
              style={{ height: `${tickHeight(cents, card.hi) * 100}%` }}
            />
          ))}
        </span>
        <span className="sr-only">
          {`Daily average, ${card.lo.toFixed(1)} to ${card.hi.toFixed(1)} cents per hour, one value per day.`}
        </span>
      </div>
    </section>
  );
}
