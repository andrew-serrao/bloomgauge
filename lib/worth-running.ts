// "Worth running?" (More › This Mac): this Mac's job pay and the account's base reward against
// what its measured power cost, over /api/energy's matched minutes (whole AC minutes with
// covered credits and a rate). Power is Apple SMC internal system power, not a wall meter.
import type { EnergyData } from './operating-response';

export type WorthState = 'no-rate' | 'warming' | 'yes' | 'base-only' | 'no';

export type Worth = {
  state: WorthState;
  hours: number;
  jobCph: number | null;
  baseCph: number | null;
  powerCph: number | null;
  netCph: number | null;
  jobNetCph: number | null;
  watts: number | null;
  rateCents: number | null;
  breakEvenCents: number | null;
  monthlyUsd: number | null;
};

// One warm hour, as own pay needs elsewhere in the app.
export const MIN_SECONDS = 3600;

export function worthRunning(e: EnergyData): Worth {
  const c = e.comparison,
    rate = e.tariff.rate,
    hours = c.seconds / 3600;
  const blank = {
    hours,
    jobCph: null,
    baseCph: null,
    powerCph: null,
    netCph: null,
    jobNetCph: null,
    watts: null,
    rateCents: rate == null ? null : rate * 100,
    breakEvenCents: null,
    monthlyUsd: null,
  };
  if (rate == null || !(rate > 0)) return { state: 'no-rate', ...blank };
  if (c.seconds < MIN_SECONDS) return { state: 'warming', ...blank };
  const jobCph = (c.inferenceUsd * 100) / hours,
    baseCph = (c.accountBaseUsd * 100) / hours,
    powerCph = (c.costUsd * 100) / hours,
    netCph = jobCph + baseCph - powerCph,
    jobNetCph = jobCph - powerCph,
    // cost = kWh × rate, so kWh = cost / rate over the same minutes.
    watts = (c.costUsd / rate / hours) * 1000,
    breakEvenCents =
      c.costUsd > 0 ? (c.inferenceUsd / c.costUsd) * rate * 100 : null;
  return {
    state: netCph <= 0 ? 'no' : jobNetCph > 0 ? 'yes' : 'base-only',
    hours,
    jobCph,
    baseCph,
    powerCph,
    netCph,
    jobNetCph,
    watts,
    rateCents: rate * 100,
    breakEvenCents,
    monthlyUsd: (netCph * 24 * 30) / 100,
  };
}
