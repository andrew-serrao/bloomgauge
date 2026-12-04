// The one "working on a request" line (Overview strip and menu bar header). It says a request
// is running, for how long, and, while a switch, stop or restart waits on it, what it waits for.
// Pure: the Overview strip and the panel header both draw what this returns.
import { servingDuration } from './serving-now';
import type { SwitchReadout } from './switch-readout';

/** The few fields of provider.servingNow this line reads (native/serving_now.py view). */
export type Working = {
  basis: 'exact' | 'proxy';
  since: number;
  draining: boolean;
  /** Darkbloom takes no new work while this request runs: a drain, or one that timed out
   * (native/serving_now.py admission_shut). */
  closed: boolean;
  remaining: number | null;
  /** One request in progress past the long-request line (serving_now.long_request_seconds: 12
   * minutes, or the model's own, but 12 once stuckFor proves it hung). A long request, not yet
   * a hung one. */
  mayBeStuck: boolean;
  /** Seconds with nothing finished and the graphics chip quiet, once that is 10 minutes or more
   * (serving_now.stuck): a hung request. Null while the chip is busy, unread, or not that long. */
  stuckFor: number | null;
  /** The graphics chip's busy percent when the Mac last read it, else null. */
  gpuPercent: number | null;
  /** When BloomGauge restarts Darkbloom by itself (Optimizer.auto_force_tick), else null. It is
   * `since` plus the model's own time (native/serving_now.py auto_force_seconds: 20 minutes, 26 on
   * Qwen 3.8 27B), so the minutes shown are always read from the two, never assumed. */
  autoForceAt: number | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

export function readWorking(value: unknown): Working | null {
  if (typeof value !== 'object' || value === null) return null;
  const v = value as Record<string, unknown>;
  if (
    (v.basis !== 'exact' && v.basis !== 'proxy') ||
    typeof v.since !== 'number' ||
    !Number.isFinite(v.since)
  )
    return null;
  return {
    basis: v.basis,
    since: v.since,
    draining: v.draining === true,
    closed: v.closed === true || v.draining === true,
    remaining: finite(v.remaining) ? v.remaining : null,
    mayBeStuck: v.mayBeStuck === true,
    stuckFor: finite(v.stuckFor) && v.stuckFor >= 0 ? v.stuckFor : null,
    gpuPercent: finite(v.gpuPercent) ? v.gpuPercent : null,
    autoForceAt: finite(v.autoForceAt) ? v.autoForceAt : null,
  };
}

/** Busy at or above this percent counts as work (native/serving_now.py PROGRESS_GPU_PERCENT). */
const CHIP_BUSY_PERCENT = 5;

/** What the graphics chip says about a long request, one sentence, or '' when it was not read. */
export function chipSentence(w: Working): string {
  if (w.gpuPercent == null) return '';
  // Rounded down, so "quiet" never shows the 5% that counts as busy.
  const percent = Math.floor(w.gpuPercent);
  return w.gpuPercent >= CHIP_BUSY_PERCENT
    ? `The graphics chip is busy (${percent}%), so it is still computing.`
    : `The graphics chip is quiet right now (${percent}%).`;
}

/** What a switch is doing around the request: `live` it runs or goes back, `waits` it was held
 * or failed at the restart step (Darkbloom's drain outlasted its wait), `to` the model. */
export type SwitchSide = { live: boolean; waits: boolean; to: string | null };

export function switchSide(
  readout: SwitchReadout | null | undefined,
  name: (id: string) => string,
): SwitchSide | null {
  if (!readout) return null;
  const live = readout.kind === 'switching' || readout.kind === 'restoring';
  const restart = readout.stages.find((s) => s.id === 'restart')?.state;
  const waits =
    (readout.kind === 'held' || readout.kind === 'failed') &&
    (restart === 'held' || restart === 'bad');
  if (!live && !waits) return null;
  return { live, waits, to: readout.to ? name(readout.to) : null };
}

export type WorkingLine = {
  /** "Working on a request · 4 min", "Finishing a request · 4 min". */
  title: string;
  /** What it waits for, or "Paid when it finishes". */
  sub: string;
  /** The light's label, a few words: "Working · 4 min", "Finishing · 4 min". */
  short: string;
  /** Darkbloom has worked on one request long enough to offer Force restart. */
  stuck: boolean;
};

export function workingLine(
  value: unknown,
  side: SwitchSide | null,
  now: number,
): WorkingLine | null {
  const w = readWorking(value);
  if (!w) return null;
  const seconds = Math.max(0, now - w.since);
  const elapsed = seconds >= 60 ? ` · ${servingDuration(seconds)}` : '';
  const likely = w.basis === 'proxy' ? 'Likely working on a request' : null;
  const waiting = w.basis === 'exact' && (w.draining || !!side?.live);
  const several = w.remaining != null && w.remaining > 1;
  const lead = likely
    ? likely
    : waiting
      ? several
        ? `Finishing ${w.remaining} requests`
        : 'Finishing a request'
      : 'Working on a request';
  let sub = 'Paid when it finishes';
  if (side?.live && waiting)
    sub = side.to ? `Then switching to ${side.to}` : 'Then switching models';
  else if (side?.waits)
    sub = side.to
      ? `Switch to ${side.to} waits for it. Tries again when it ends`
      : 'The switch waits for it. Tries again when it ends';
  else if (waiting) sub = 'Darkbloom waits for it to finish';
  // Darkbloom's drain timed out and takes no work: BloomGauge restarts it when this much is up.
  if (w.autoForceAt != null) {
    const minutes = Math.max(1, Math.ceil((w.autoForceAt - now) / 60));
    sub =
      w.autoForceAt <= now
        ? 'Restarting Darkbloom now. The request is dropped, unpaid'
        : `Takes no new work. Restarts Darkbloom in ${minutes} min if it is still running`;
  }
  const short = likely
    ? 'Likely working'
    : w.autoForceAt != null
      ? 'No new work'
      : side?.waits
        ? 'Switch waiting'
        : waiting
          ? 'Finishing'
          : 'Working';
  return {
    title: `${lead}${elapsed}`,
    sub,
    short: `${short}${elapsed}`,
    stuck: w.mayBeStuck,
  };
}
