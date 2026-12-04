// Overview's live CPU, GPU and power graphs (Andrew, Oct 20: option A, Activity Monitor style,
// under the pulse meter). The readings are the snapshot's hardware block, the same ones the
// Hardware card and the Power and GPU cards read; the page keeps the last two minutes of them.
import { liveGpu, livePower, type PowerHardware } from './power-widgets';

/** Two minutes at the live tab's one snapshot a second. */
export const LOAD_POINTS = 120;

export type LoadHardware = PowerHardware & { cpuPercent?: number | null };
export type LoadReading = {
  at: number;
  cpu: number | null;
  gpu: number | null;
  watts: number | null;
};

const finite = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n);

/** One reading from a snapshot, timed by the hardware block (or the snapshot when the block
 * has no time of its own); null with neither. */
export function loadReading(
  hardware: LoadHardware | null | undefined,
  snapshotAt: number | null | undefined,
  connected: boolean,
): LoadReading | null {
  const at = finite(hardware?.at) ? hardware.at : snapshotAt;
  if (!hardware || !finite(at)) return null;
  const cpu =
    connected && finite(hardware.cpuPercent)
      ? Math.min(100, Math.max(0, hardware.cpuPercent))
      : null;
  return {
    at,
    cpu,
    gpu: liveGpu(hardware, connected).percent,
    watts: livePower({
      hardware: { ...hardware, at },
      snapshotAt,
      connected,
      now: snapshotAt ?? at,
    }).watts,
  };
}

/** The readings with this one added: once per hardware time, in time order, the newest
 * `points` kept. */
export function addReading(
  readings: readonly LoadReading[],
  reading: LoadReading | null,
  points = LOAD_POINTS,
): LoadReading[] {
  if (!reading) return [...readings];
  const last = readings[readings.length - 1];
  if (last && reading.at <= last.at) return [...readings];
  return [...readings, reading].slice(-points);
}

/** The newest known value of one series, for the number over its graph. */
export function latestValue(
  readings: readonly LoadReading[],
  key: 'cpu' | 'gpu' | 'watts',
): number | null {
  const last = readings[readings.length - 1];
  return last && finite(last[key]) ? last[key] : null;
}
