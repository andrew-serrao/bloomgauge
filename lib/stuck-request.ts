// A request Darkbloom reports as in progress past the long-request line: 12 minutes, or the
// model's own (18 on Qwen 3.5 9B, 24 on Qwen 3.8 27B: native/serving_now.py MAY_BE_STUCK_SECONDS
// and MAY_BE_STUCK_MODEL_SECONDS; one the Mac proves hung keeps 12 on every model; the snapshot's
// provider.servingNow.mayBeStuck), and the Force restart that ends it.
// Oct 20 (TheSilverSmurfer, #bloomgauge): a looping Qwen 3.5 9B
// ran 10-16 minutes with the GPU full and $0, and a plain `darkbloom stop` would not drain it.
// Darkbloom samples greedily by default and has no loop guard, so a loop runs to its output cap
// (65,536 tokens for Qwen 3.5 9B: about 20 minutes at 55 tokens a second). Force restart is
// POST /api/optimizer/control {action: 'force-restart-darkbloom', requestId}; the Mac checks again
// and sends `darkbloom restart --force`, which cancels the request (it is not paid).
//
// Oct 24 (Andrew: "it's showing 'maybe stuck' instead of saying that it's working. Why ... not
// telling me for sure that it's stuck or for sure that it's working?"). BloomGauge knows for sure
// that a request is in flight, how long ago anything last finished, and what the graphics chip
// reads. It cannot tell a long answer from a loop. So it now says one of two things:
//   Long request: past the long-request line, the chip busy recently or unread. Still working.
//   Looks stuck: nothing finished for 10 minutes and the chip quiet (servingNow.stuckFor).
// Oct 25 (Andrew): "Looks stuck", not "Stuck": BloomGauge sees the clock and the chip, not the model.

import { chipSentence, readWorking } from './working-line';

export const FORCE_RESTART_ACTION = 'force-restart-darkbloom';
export const LONG_TITLE = 'Long request';
export const LONG_TEXT =
  'BloomGauge cannot tell a very long answer from a loop. It pays only when the request finishes.';
export const STUCK_TITLE = 'Looks stuck';
export const STUCK_TEXT =
  'Nothing has finished and the graphics chip is quiet, so this request looks hung. It pays only when it finishes.';
export const FORCE_RESTART = 'Force restart';
export const FORCE_RESTART_CONFIRM_TITLE = 'Force restart Darkbloom?';
export const FORCE_RESTART_CONFIRM_TEXT =
  'This ends the request it is working on, which will not be paid. Darkbloom is back in a few minutes.';
export const FORCE_RESTART_SENT = 'Restarting Darkbloom now.';
export const FORCE_RESTART_FAILED =
  'The restart wasn’t accepted. Try again in a minute.';

// Restart Darkbloom's confirm (Control › Now) while one request is past the long-request line
// (Andrew, Oct 21): the plain restart waits for it, so the confirm offers both.
export const RESTART_WAIT = 'Wait for the request';
export const RESTART_DROP = 'Restart now (drops the request, unpaid)';
export const RESTART_BUSY_TEXT =
  'Darkbloom has worked on one request for a long time. Waiting restarts it when that request ends. Restarting now ends it, and it will not be paid.';

const rec = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);

/** servingNow.mayBeStuck, read strictly: only a real `true` from the Mac. */
export function readMayBeStuck(serving: unknown): boolean {
  return rec(serving) && serving.mayBeStuck === true;
}

export type StuckNotice = {
  kind: 'long' | 'stuck';
  title: string;
  text: string;
};

/** The notice under the Overview's working line: null until one request is past the long-request
 * line, then "Long request" (still working) or, once the Mac also saw nothing finish and the
 * chip quiet for 10 minutes, "Looks stuck". */
export function stuckNotice(serving: unknown): StuckNotice | null {
  const w = readWorking(serving);
  if (!w?.mayBeStuck) return null;
  if (w.stuckFor != null)
    return { kind: 'stuck', title: STUCK_TITLE, text: STUCK_TEXT };
  return {
    kind: 'long',
    title: LONG_TITLE,
    text: [chipSentence(w), LONG_TEXT].filter(Boolean).join(' '),
  };
}

export function forceRestartRequest(requestId: string) {
  return { action: FORCE_RESTART_ACTION, requestId };
}

/** The reply to a Force restart: what to say under the notice. */
export function forceRestartAnswer(value: unknown): {
  ok: boolean;
  text: string;
} {
  const r = rec(value) && rec(value.restart) ? value.restart : null;
  if (r?.ok === true) return { ok: true, text: FORCE_RESTART_SENT };
  const reason =
    typeof r?.reason === 'string' && r.reason.trim()
      ? r.reason.trim()
      : rec(value) && typeof value.error === 'string' && value.error.trim()
        ? value.error.trim()
        : FORCE_RESTART_FAILED;
  return { ok: false, text: reason };
}
