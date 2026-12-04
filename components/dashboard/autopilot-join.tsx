'use client';
// Control › Now while the person joins Darkbloom Autopilot (Andrew, Oct 24: "animations/logic
// for when users switch to autopilot"). The Confirm bar becomes a three-step bar while Darkbloom
// works, then a short result: joined (the check draws in), or why not with Try again. Words
// stay few; the explanation is the ⓘ. Everything reads GET /api/autopilot's `command`, so the
// Mac and the phone show the same thing.
import { CircleAlert, CircleCheck, LoaderCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  JOIN_BAR,
  JOIN_STEP_LABELS,
  JOIN_TIP,
  joinElapsed,
  joinStep,
  joinWaiting,
  type AutopilotCommand,
} from '@/lib/autopilot';
import { InfoTip } from './info-tip';
import './autopilot-join.css';

/** Darkbloom is joining this Mac to Autopilot: the lit step, how long, and the ⓘ. */
export function JoinProgress({
  command,
  at,
  onCancel,
}: {
  command: AutopilotCommand;
  /** The Mac's clock as the last reading carried it (seconds). */
  at: number;
  /** Cancel, offered only while nothing has been sent to Darkbloom yet. */
  onCancel?: () => void;
}) {
  const step = joinStep(command.stage);
  const waiting = command.stage === 'waiting';
  return (
    <output
      className="join-progress"
      data-waiting={waiting || undefined}
      aria-live="polite"
    >
      <span className="join-progress-head">
        <LoaderCircle size={18} aria-hidden="true" className="spin" />
        <strong>{waiting ? 'Waiting to join' : 'Joining Autopilot'}</strong>
        <small>{joinElapsed(command, at)}</small>
        <InfoTip label="About joining Autopilot">{JOIN_TIP}</InfoTip>
      </span>
      <ol className="join-steps" aria-label="Joining steps">
        {JOIN_BAR.map((stage, i) => (
          <li
            key={stage}
            data-state={i < step ? 'done' : i === step ? 'active' : 'next'}
            aria-current={i === step ? 'step' : undefined}
          >
            <span className="join-bar" aria-hidden="true" />
            <span className="join-step-label">{JOIN_STEP_LABELS[stage]}</span>
          </li>
        ))}
      </ol>
      {joinWaiting(command) && (
        <small className="join-waiting">{joinWaiting(command)}</small>
      )}
      {waiting && onCancel && (
        <Button variant="ghost" className="join-cancel" onClick={onCancel}>
          Cancel
        </Button>
      )}
    </output>
  );
}

/** A Join that ended without enrolling: what happened in a word, why behind the ⓘ, and the way
 * on. `failed`: Darkbloom refused (nothing changed). `unconfirmed`: it never said yes in time. */
export function JoinProblem({
  command,
  onRetry,
  onDismiss,
  retryBusy = false,
}: {
  command: AutopilotCommand;
  onRetry: () => void;
  onDismiss: () => void;
  retryBusy?: boolean;
}) {
  const failed = command.status === 'failed';
  return (
    <div className="join-problem" role="status" data-status={command.status}>
      <span className="join-progress-head">
        <CircleAlert size={18} aria-hidden="true" />
        <strong>{failed ? 'Didn’t join Autopilot' : 'Not confirmed yet'}</strong>
        <InfoTip label="What happened">{command.detail}</InfoTip>
      </span>
      <div className="join-problem-actions">
        <em className="join-tag">{failed ? 'Still on Manual' : 'Checking'}</em>
        <Button variant="ghost" onClick={onDismiss}>
          Dismiss
        </Button>
        <Button variant="outline" disabled={retryBusy} onClick={onRetry}>
          {failed ? 'Try again' : 'Check again'}
        </Button>
      </div>
    </div>
  );
}

/** The result line of a finished Join, with the check drawn in once. */
export function JoinedLine({ command }: { command: AutopilotCommand }) {
  return (
    <div className="join-done" role="status" aria-live="polite">
      <CircleCheck size={20} aria-hidden="true" className="join-check" />
      <strong>Joined Autopilot</strong>
      <InfoTip label="What happens now">{command.detail}</InfoTip>
    </div>
  );
}
