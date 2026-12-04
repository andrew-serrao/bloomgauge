// What the Models screen says at the top: what BloomGauge (or the Manager) is doing with the
// model right now, and whether a pick can be taken. Reads the 2-second model-control status
// (GET /api/model-control: switchingBy, switchingSince, switchEstimateSeconds, managerPick,
// busyKind) and, when the Manager is on, its headline (managerHeadline, the Manager card's own
// title). Pure, so the words are tested (model-activity.test.mjs).
import type { ManualControl } from './manual-control';
import {
  duration,
  managerHeadline,
  type ManagerView,
  type Tone,
} from './optimizer-manager';

export type ModelActivity = {
  /** One plain line for the top of the screen; '' when there is nothing to add. */
  line: string;
  tone: Tone;
  /** A pick can't be taken now: the action button waits. */
  busy: boolean;
  /** The action button's text while busy. */
  wait: string;
  /** Under the button while busy: when a pick can be made again. */
  hint: string;
};

type Label = (id: string) => string;
const same: Label = (id) => id;
const idle: ModelActivity = {
  line: '',
  tone: 'good',
  busy: false,
  wait: '',
  hint: '',
};

/** " · back to work in about 2 min", from this Mac's usual time to ready, else the time so far. */
export function switchTime(
  since: number | null | undefined,
  estimate: number | null | undefined,
  now: number,
): string {
  if (since == null || !Number.isFinite(since)) return '';
  const elapsed = Math.max(0, now - since);
  if (estimate != null && Number.isFinite(estimate) && estimate > 0) {
    const left = estimate - elapsed;
    if (left >= 90)
      return ` · back to work in about ${Math.round(left / 60)} min`;
    if (left > -60) return ' · almost ready';
    return ` · taking longer than usual (${duration(elapsed)} so far)`;
  }
  return elapsed < 60
    ? ' · just started'
    : ` · started ${duration(elapsed)} ago`;
}

/** Why the Manager holds its home model, in a few words (ManagerHome.source). */
function holdReason(source: string | null | undefined): string {
  if (source === 'history') return 'the best-paying model on this Mac';
  if (source === 'network') return 'the best model on Macs like yours';
  if (source === 'current') return 'the model serving when it started';
  if (source === 'recommended') return 'recommended now';
  return '';
}

export function modelActivity({
  control,
  manager = null,
  label = same,
  now = Date.now() / 1000,
}: {
  /** The fresh model-control status; null while unknown or stale (nothing is said). */
  control: ManualControl | null;
  /** The Manager's view while it is on (null when off, legacy or not loaded). */
  manager?: ManagerView | null;
  label?: Label;
  now?: number;
}): ModelActivity {
  if (!control) return idle;
  const current = control.currentModel ?? null;
  const pick = control.managerPick ?? null;
  const target = control.switchingModel ?? control.queuedModel ?? null;
  if (control.providerControl.operationPending && !control.switching)
    // Start or Stop Darkbloom from these controls.
    return {
      line: 'Waiting for Darkbloom…',
      tone: 'working',
      busy: true,
      wait: 'One moment…',
      hint: 'Try again when it’s done.',
    };
  if (control.switching) {
    const name = target ? label(target) : 'the model';
    const time = switchTime(
      control.switchingSince,
      control.switchEstimateSeconds,
      now,
    );
    const by = control.switchingBy;
    const restart = !!target && target === current && by !== 'you';
    const line =
      by === 'you' || (pick && pick === target)
        ? `Switching to your pick, ${name}${time}`
        : by === 'manager'
          ? `The Manager is ${restart ? 'restarting' : 'switching to'} ${name}${time}`
          : by === 'optimizer'
            ? `The Manager is switching to ${name}${time}`
            : `BloomGauge is ${restart ? 'restarting' : 'switching to'} ${name}${time}`;
    const yours = by === 'you' || (!!pick && pick === target);
    return {
      line,
      tone: 'working',
      busy: true,
      wait: yours ? 'Switch in progress' : 'Wait for this switch to finish',
      hint: yours
        ? 'You can pick again once it’s ready.'
        : 'You can pick a model when it finishes.',
    };
  }
  if (control.queuedModel) {
    const name = label(control.queuedModel);
    const mine = (control.requestedKind ?? 'manual') === 'manual';
    return {
      line: mine
        ? `Your switch to ${name} is queued${pick ? '; it becomes your pick' : ''}`
        : `BloomGauge is about to switch back to ${name}`,
      tone: 'working',
      busy: true,
      wait: mine ? 'Switch queued' : 'Wait for this switch to finish',
      hint: mine
        ? 'Cancel it below, or wait.'
        : 'You can pick a model when it finishes.',
    };
  }
  const busy = control.busyKind;
  if (busy === 'warmup' || busy === 'command') {
    return {
      line:
        busy === 'warmup'
          ? `Checking that ${current ? label(current) : 'the model'} is warm`
          : 'BloomGauge is finishing a Darkbloom command',
      tone: 'working',
      busy: true,
      wait: 'One moment…',
      hint: 'Try again in a few seconds.',
    };
  }
  if (busy === 'update' || busy === 'closing') {
    return {
      line:
        busy === 'update'
          ? 'BloomGauge is preparing an update'
          : 'BloomGauge is closing',
      tone: 'attention',
      busy: true,
      wait: 'Model changes wait',
      hint:
        busy === 'update'
          ? 'Waits for the update to finish.'
          : 'Try again after BloomGauge reopens.',
    };
  }
  if (!manager?.active) return idle;
  const head = managerHeadline(manager, current, label, now);
  if (head.kind === 'hold' && manager.home) {
    const home = label(manager.home.model);
    const why = manager.pinned ? '' : holdReason(manager.home.source);
    return {
      ...idle,
      line: manager.pinned
        ? `The Manager is keeping your pick, ${home}, running`
        : `The Manager is keeping ${home} loaded${why ? ` (${why})` : ''}`,
    };
  }
  return { ...idle, line: `Manager · ${head.title}`, tone: head.tone };
}
