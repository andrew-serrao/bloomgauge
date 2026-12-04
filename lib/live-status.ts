// The one live status of a Mac's Darkbloom (1.63, Andrew Oct 21: "one clear indicator ... for
// every single user live", each state explained on hover). Pure: the Pulse light, the Control >
// Now row and the Overview banner all draw what this returns, so they can never say different
// things. The words are the glossary's (lib/glossary.ts MAC_STATES) plus Working, which is a
// request running right now: a different thing from Serving (a paid job in the last 10 min).
//
// Oct 24 (Andrew: "it's showing 'maybe stuck' instead of saying that it's working"): BloomGauge
// knows for sure that a request is in flight, how long it has run, and what the graphics chip
// reads. It cannot tell a very long answer from a loop. So a request past the long-request line
// (servingNow.mayBeStuck: 12 minutes, or the model's own line, native/serving_now.py
// MAY_BE_STUCK_MODEL_SECONDS) reads "Working on a long request", and "Looks stuck" only when the
// Mac also saw nothing finish and the chip quiet for 10 minutes (servingNow.stuckFor: a hung
// request, which the Manager's own stall checks already treat as proven). A model's longer line
// (18 on Qwen 3.5 9B, 24 on Qwen 3.8 27B, whose normal full-length answer takes about 21) never
// delays that: a hung request keeps 12 minutes on every model (serving_now.long_request_seconds).
// Oct 25 (Andrew: "Looks stuck"): "looks", not "is", because BloomGauge sees the clock and the
// chip, not the model. Oct 25 (Andrew: the automatic restart "should adjust per model"): its time
// is the model's own too (servingNow.autoForceAt, native/serving_now.py auto_force_seconds: 20
// minutes, 26 on Qwen 3.8 27B, 20 again once the chip proves a request hung), so the sentences
// below say the minutes the Mac sends, never a fixed 20.
//
// Priority, the first that is true wins:
//   Offline / Can't reach > Stopped (unless a request is still finishing) > Switching (a held
//   switch says "Switch waiting"; one behind a request Darkbloom's drain waits for, "Waiting for
//   a request to finish") > Loading > Looks stuck (a hung request) > Working on a long request >
//   Working > Serving > Waiting for paid jobs > Not earning > Checking.
import {
  PAUSED_WORD,
  PAUSE_AFTER,
  type MacState,
  type PauseBy,
} from './glossary';
import { servingDuration } from './serving-now';
import {
  chipSentence,
  readWorking,
  type SwitchSide,
  type Working,
} from './working-line';

export type StatusKey =
  | 'offline'
  | 'unreachable'
  | 'stopped'
  | 'switching'
  | 'switch-waiting'
  | 'loading'
  | 'working'
  | 'long'
  | 'stuck'
  | 'serving'
  | 'waiting'
  | 'not-earning'
  | 'checking';

/** purple: busy changing or working; green: serving; gold: needs a look soon; amber: a fault;
 * grey: quiet. Colour is never the only cue: every state has its word. */
export type StatusTone = 'purple' | 'green' | 'gold' | 'amber' | 'grey';

export type LiveStatus = {
  key: StatusKey;
  /** "Working", "Serving", "Waiting for paid jobs", "Stopped": the glossary word. */
  word: string;
  /** One short phrase after the word: "on a request · 8 min", "by you". May be empty. */
  sub: string;
  /** The word and its phrase on one line: "Working on a request · 8 min". */
  label: string;
  /** The same in few words for a narrow place (the Pulse tile): "Working · 8 min". */
  short: string;
  tone: StatusTone;
  /** The light breathes: something is in progress right now. */
  live: boolean;
  /** One sentence for the hover (and the tap on a touch screen). */
  explain: string;
};

/** What the status reads. `base`: the glossary word from the Mac's summary (lib/my-macs.ts
 * macState); `reason`: its reason from the summary (native/machines.py REASONS). */
export type StatusInput = {
  base: MacState | null;
  reason?: string | null;
  /** Who holds Darkbloom on purpose while `base` is Stopped (the summary's `pause`): it reads
   * "Paused for power", not "Stopped by you" (Andrew, Oct 27). */
  pause?: PauseBy | null;
  /** provider.servingNow, raw. */
  working?: unknown;
  side?: SwitchSide | null;
  /** The snapshot's clock, epoch seconds, which servingNow.since is measured on. */
  now: number;
};

const REASON_WORDS: Record<string, string> = {
  'by-you': 'by you',
  'by-bloomgauge': 'by BloomGauge',
  update: 'for an update',
  'not-running': 'not running',
  'load-failed': 'the model did not load',
  'not-counted': 'not counted',
  'not-routed': 'not routed',
  'darkbloom-side': 'Darkbloom side',
};

/** Guardian's soft verdicts (native/machines.py UNBACKED): a read, not a fault, so the word
 * stays "Waiting for paid jobs" and the hover adds it. */
const SOFT_REASONS = ['not-routed', 'not-counted', 'darkbloom-side'];

const STOPPED_EXPLAIN: Record<string, string> = {
  'by-you': 'Darkbloom is not running because you stopped it.',
  'by-bloomgauge':
    'BloomGauge stopped Darkbloom to switch models or repair it. It starts again by itself.',
  update: 'Darkbloom is updating and starts again by itself.',
};

const PAUSED_EXPLAIN: Record<PauseBy, string> = {
  battery:
    'BloomGauge paused Darkbloom because this Mac is on battery. It serves again by itself when the Mac is plugged in.',
  user: 'You paused Darkbloom. It serves again when you resume.',
  addon:
    'A Darkbloom add-on holds this Mac, so BloomGauge leaves Darkbloom alone until it lets go.',
};

const minutes = (seconds: number) =>
  seconds >= 60 ? ` · ${servingDuration(seconds)}` : '';

/** The automatic restart, when BloomGauge has one waiting for this request, at the minutes the
 * Mac chose for the model running (servingNow.autoForceAt less servingNow.since). */
const autoRestart = (w: Working) =>
  w.autoForceAt != null
    ? ` BloomGauge restarts Darkbloom by itself at ${Math.max(1, Math.round((w.autoForceAt - w.since) / 60))} minutes if the request is still running.`
    : '';

export function liveStatus(input: StatusInput): LiveStatus {
  const { short, ...s } = decide(input);
  const label = s.sub ? `${s.word} ${s.sub}` : s.word;
  return { ...s, label, short: short ?? label };
}

function decide(
  input: StatusInput,
): Omit<LiveStatus, 'label' | 'short'> & { short?: string } {
  const { base, side = null, now } = input;
  const reason = input.reason ?? null;
  const w: Working | null = readWorking(input.working);
  const elapsed = w ? minutes(Math.max(0, now - w.since)) : '';
  const finishing = !!w && (w.draining || !!side?.live || base === 'Switching');
  const to = side?.to ?? null;

  if (base === 'Offline')
    return {
      key: 'offline',
      word: 'Offline',
      sub: '',
      tone: 'grey',
      live: false,
      explain: 'This Mac has not reported to BloomGauge for a while.',
    };
  if (base === "Can't reach")
    return {
      key: 'unreachable',
      word: "Can't reach",
      sub: '',
      tone: 'grey',
      live: false,
      explain: "BloomGauge can't reach that Mac's dashboard right now.",
    };
  if (base === 'Stopped' && !w && input.pause)
    return {
      key: 'stopped',
      word: PAUSED_WORD,
      sub: PAUSE_AFTER[input.pause],
      tone: 'grey',
      live: false,
      explain: PAUSED_EXPLAIN[input.pause],
    };
  if (base === 'Stopped' && !w)
    return {
      key: 'stopped',
      word: 'Stopped',
      sub: reason && REASON_WORDS[reason] ? REASON_WORDS[reason] : '',
      tone: 'grey',
      live: false,
      explain:
        (reason && STOPPED_EXPLAIN[reason]) || 'Darkbloom is not running.',
    };
  if (side?.waits && w)
    return {
      key: 'switch-waiting',
      word: 'Switch waiting',
      short: `Switch waiting${elapsed}`,
      sub: `on a request${elapsed}`,
      tone: 'gold',
      live: false,
      explain: `The switch${to ? ` to ${to}` : ''} waited for a long request and did not start. BloomGauge tries again when the request ends.${
        w.mayBeStuck
          ? ` That request has run ${servingDuration(Math.max(0, now - w.since))}${
              w.stuckFor != null ? ' and looks hung: the graphics chip is quiet' : ''
            }. Restart Darkbloom > Restart now ends it, unpaid.`
          : ''
      }${autoRestart(w)}`,
    };
  // Oct 24: a switch held behind a request with Darkbloom's admission shut (a drain, or one
  // that timed out) earns nothing until that request ends: it says so, not "Switching" at $0.
  if ((base === 'Switching' || side?.live) && w?.closed)
    return {
      key: 'switching',
      word: 'Waiting for a request to finish',
      short: `Waiting on a request${elapsed}`,
      sub: `· not taking new work${elapsed}`,
      // Its drain timed out (admission shut, no drain running): gold, a look soon.
      tone: w.draining ? 'purple' : 'gold',
      live: true,
      explain: `Darkbloom is not taking new work until the request it is on finishes, so it earns nothing new until then. ${
        w.draining
          ? `Then it switches${to ? ` to ${to}` : ''}.`
          : 'Its wait for that request ran out, so BloomGauge reopens it when the request ends.'
      }${autoRestart(w)}`,
    };
  if (base === 'Switching' || side?.live)
    return {
      key: 'switching',
      word: 'Switching',
      short: w ? 'Switching · finishing' : 'Switching',
      sub: w ? '· finishing a request first' : to ? `to ${to}` : '',
      tone: 'purple',
      live: true,
      explain: w
        ? `Changing models${to ? ` to ${to}` : ''}. Darkbloom finishes the request it is on first (up to 10 minutes), then switches.`
        : `Changing models${to ? ` to ${to}` : ''}. Earning pauses until the new model is ready.`,
    };
  if (base === 'Loading' && !w)
    return {
      key: 'loading',
      word: 'Loading',
      sub: '',
      tone: 'purple',
      live: true,
      explain: 'A model is loading into memory. Jobs start when it is ready.',
    };
  if (w && w.mayBeStuck && w.stuckFor != null) {
    const chip =
      w.gpuPercent != null ? ` (${Math.floor(w.gpuPercent)}%)` : '';
    return {
      key: 'stuck',
      word: 'Looks stuck',
      short: `Looks stuck${elapsed}`,
      sub: `on a request${elapsed}`,
      tone: 'amber',
      live: false,
      explain: `Darkbloom says a request is running, but nothing has finished for ${servingDuration(w.stuckFor)} and the graphics chip is quiet${chip}. That looks like a hung request, not a long one. Force restart ends it, and a request ended that way is not paid.${autoRestart(w)}`,
    };
  }
  if (w && w.mayBeStuck)
    return {
      key: 'long',
      word: 'Working',
      short: `Working${elapsed}`,
      sub: `on a long request${elapsed}`,
      tone: 'gold',
      live: true,
      explain:
        [
          `This request has run ${servingDuration(Math.max(0, now - w.since))}.`,
          chipSentence(w),
          'BloomGauge cannot see how far it has got, so it cannot tell a very long answer from a loop.',
          'It pays when it finishes. Force restart ends it, and a request ended that way is not paid.',
        ]
          .filter(Boolean)
          .join(' ') + autoRestart(w),
    };
  if (w)
    return {
      key: 'working',
      word: 'Working',
      short: `Working${elapsed}`,
      sub: `${finishing ? 'on the last request' : 'on a request'}${elapsed}`,
      tone: 'purple',
      live: true,
      // The automatic restart is announced from the default line (12 minutes), before a model's
      // own long-request line (18 on Qwen 3.5 9B, 24 on Qwen 3.8 27B), so this text can carry it too.
      explain:
        (finishing
          ? 'Darkbloom is finishing a request before it stops or restarts. It pays when the request finishes.'
          : 'Darkbloom is working on a request right now. It pays only when the request finishes, so $0 until then is normal.') +
        autoRestart(w),
    };
  if (base === 'Serving')
    return {
      key: 'serving',
      word: 'Serving',
      sub: '',
      tone: 'green',
      live: false,
      explain: 'Ready, and a paid job came in within the last 10 minutes.',
    };
  if (base === 'Idle')
    return {
      key: 'waiting',
      word: 'Waiting for paid jobs',
      sub: '',
      tone: 'grey',
      live: false,
      explain: `Ready, with nothing running and no paid job in the last 10 minutes. Darkbloom sends work when the network needs it.${
        reason && SOFT_REASONS.includes(reason)
          ? ` Guardian’s read: paid work is not reaching this Mac (${REASON_WORDS[reason]}).`
          : ''
      }`,
    };
  if (base === 'Not earning')
    return {
      key: 'not-earning',
      word: 'Not earning',
      sub: reason && REASON_WORDS[reason] ? `· ${REASON_WORDS[reason]}` : '',
      tone: 'amber',
      live: false,
      explain: `Darkbloom is running, but paid work is not reaching this Mac${reason && REASON_WORDS[reason] ? ` (${REASON_WORDS[reason]})` : ''}.`,
    };
  return {
    key: 'checking',
    word: 'Checking',
    sub: '',
    tone: 'grey',
    live: false,
    explain: 'Reading this Mac’s status.',
  };
}
