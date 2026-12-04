// The Manager's limits: numeric ranges for each Fine-tune control (mirrors
// native/demand_optimizer.py RANGES).

export type TunedKey =
  | 'minRunMinutes'
  | 'confirmationMinutes'
  | 'maxSwitchesPerDay'
  | 'maxDowntimeMinutes'
  | 'memoryHeadroomGB';

export const tuningRanges: Record<
  TunedKey,
  { min: number; max: number; step: number }
> = {
  minRunMinutes: { min: 15, max: 480, step: 15 },
  confirmationMinutes: { min: 1, max: 60, step: 1 },
  maxSwitchesPerDay: { min: 1, max: 48, step: 1 },
  maxDowntimeMinutes: { min: 5, max: 120, step: 5 },
  memoryHeadroomGB: { min: 1, max: 8, step: 0.5 },
};

/** Clamp to the range and snap to its step, avoiding float drift (0.1 + 0.2). */
export function snap(key: TunedKey, value: number) {
  const { min, max, step } = tuningRanges[key];
  if (!Number.isFinite(value)) return min;
  const steps = Math.round((Math.min(max, Math.max(min, value)) - min) / step);
  return Number((min + steps * step).toFixed(3));
}
