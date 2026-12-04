// First "Manager on": a short explainer of what the Manager does.
export const introSeenKey = 'bloom-optimizer-intro-seen-v1';

/** What "Manager on" does (native/manager.py). No learning trials. */
export const managerIntroPoints: { title: string; text: string }[] = [
  {
    title: 'Runs the recommended model',
    text: 'It runs the model expected to pay most on this Mac right now, from this Mac’s own pay when it has enough, else Macs like it. Or choose a model on Now and it keeps that one.',
  },
  {
    title: 'Recovers by itself',
    text: 'If a switch fails or no model is ready for about ten minutes, it restores the model it ran before instead of turning itself off. If two restores in a row fail, it tells you and keeps retrying.',
  },
  {
    title: 'Moves only when pay clearly favors it',
    text: 'It switches only after another model has been recommended for 15 minutes and still pays clearly more once the restart is counted, at most twice an hour.',
  },
];
