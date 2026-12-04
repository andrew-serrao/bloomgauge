'use client';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
} from '@/components/ui/select';
import {
  PULSE_WINDOW_CONTROL_LABEL,
  pulseWindowChipLabel,
  pulseWindowChips,
  type PulseWindow,
} from '@/lib/earnings-pulse';

/**
 * The window the meter's ¢/h averages, right under the meter (Andrew, Oct 7: "Can we make the pulse
 * timeframe change option more obvious?"). It doubles as the small "30 min avg" label he
 * approved for the meter. Where the meter's column is wide enough: the four windows as one
 * small segmented row, like the hourly bars' ranges. In a phone's half-width column: one
 * compact chip ("30 min avg") that opens the same four. The choice is the Pulse card's own,
 * and this is its one control (1.62 polish: Pulse settings no longer repeat it). Now ¢/h is the
 * 30 minutes only (glossary); on another window the number reads "per hour · 5 min".
 */
export function PulseWindowChoice({
  value,
  onChange,
}: {
  value: PulseWindow;
  onChange: (value: string) => void;
}) {
  return (
    <div className="pulse-window">
      <div className="pulse-window-row">
        <span className="pulse-window-prefix" aria-hidden="true">
          avg
        </span>
        <div
          className="demand-glance-ranges pulse-window-ranges"
          role="group"
          aria-label={PULSE_WINDOW_CONTROL_LABEL}
        >
          {pulseWindowChips.map((chip) => (
            <button
              key={chip.value}
              type="button"
              aria-pressed={value === chip.value}
              onClick={() => onChange(chip.value)}
            >
              {chip.label}
            </button>
          ))}
        </div>
      </div>
      <Select
        value={value}
        onValueChange={(next) => next != null && onChange(String(next))}
        items={[...pulseWindowChips]}
      >
        <SelectTrigger
          className="pulse-window-chip"
          aria-label={`${PULSE_WINDOW_CONTROL_LABEL}: ${pulseWindowChipLabel(value)}`}
        >
          <span>{pulseWindowChipLabel(value)} avg</span>
        </SelectTrigger>
        <SelectContent className="choice-menu pulse-window-menu">
          {pulseWindowChips.map((chip) => (
            <SelectItem key={chip.value} value={chip.value}>
              {chip.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}
