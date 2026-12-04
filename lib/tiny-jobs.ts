// Tiny requests, said on the Overview (Andrew, Oct 23): jobs that paid $0.000002 or less, like
// the 1-token calls that reached his Mac from 00:00 UTC. The collector counts them in each pulse
// window (native/live_earnings.py `tiny`, rule in native/tiny_jobs.py); this decides when a
// wave is worth a sentence and splits the hour's jobs and pay. Never says who sends them, never
// says anything about the network: only this Mac's own jobs.
import type { EarningsPulseData } from './earnings-pulse';

/** native/tiny_jobs.py MIN_JOBS and MIN_SHARE: fewer jobs say nothing; this share is "on". */
export const WAVE_MIN_JOBS = 20;
export const WAVE_MIN_SHARE = 0.3;

export type TinyHour = {
  jobs: number;
  tiny: number;
  normal: number;
  /** Dollars the tiny jobs paid, and what the rest paid. */
  tinyUsd: number;
  normalUsd: number;
};

type Window = EarningsPulseData['windows'][string] | null | undefined;

/** The last hour's split when tiny jobs are a wave (20+ jobs, 30%+ of them tiny), else null.
 * An older collector sends no `tiny`: null, so nothing is said that was not counted. */
export function tinyWave(window: Window): TinyHour | null {
  if (!window) return null;
  const { jobs, tiny, microUsd, tinyMicroUsd } = window;
  if (
    typeof jobs !== 'number' ||
    typeof tiny !== 'number' ||
    typeof tinyMicroUsd !== 'number' ||
    !Number.isFinite(jobs) ||
    !Number.isFinite(tiny) ||
    jobs < WAVE_MIN_JOBS ||
    tiny > jobs ||
    tiny / jobs < WAVE_MIN_SHARE
  )
    return null;
  const total = Number.isFinite(microUsd) ? microUsd : tinyMicroUsd;
  return {
    jobs,
    tiny,
    normal: jobs - tiny,
    tinyUsd: tinyMicroUsd / 1e6,
    normalUsd: Math.max(0, total - tinyMicroUsd) / 1e6,
  };
}

/** The chip: the share of the last hour's jobs that paid almost nothing, "84% near-zero pay". */
export const tinyWaveChip = (h: TinyHour) =>
  `${Math.round((h.tiny / h.jobs) * 100)}% near-zero pay`;

/** Behind the chip's ⓘ: what those jobs are, the hour split in two numbers, and why busy can
 * still mean low pay. */
export const tinyWaveTip = (h: TinyHour, money: (usd: number) => string) =>
  `${Math.round((h.tiny / h.jobs) * 100)}% of this Mac’s jobs in the last hour paid $0.000002 or less (about 1 token each). ${h.normal.toLocaleString('en-US')} normal jobs paid ${money(h.normalUsd)}, ${h.tiny.toLocaleString('en-US')} near-zero jobs paid ${money(h.tinyUsd)}. Network demand counts every request, so busy can still mean low pay. Providers have no setting to refuse them.`;
