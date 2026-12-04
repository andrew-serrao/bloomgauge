// What is drawn on the readout card, and the one-shot motion that goes with a change (1.61
// G1): a pure reducer, so the card only has to dispatch what lightQueue says (lib/
// switch-readout-view.ts) and draw the result. A light that turns green pops and sends up its
// caption, one that fails shakes, one that is held sends up its reason; the last light turning
// green glows the whole card. Nothing here plays for the first look at a switch, for a ready
// or checking model's quiet changes (no caption), or with reduced motion (the card then draws
// every change at once with `animate` false).
import type { LightId, LightState } from './switch-readout';

export type PlayBurst = {
  key: number;
  index: number;
  text: string;
  tone: 'ok' | 'bad' | 'hold';
};
export type PlayState = {
  /** The six states drawn right now. */
  shown: LightState[];
  /** The lights popping or shaking until their animation ends. */
  fx: Record<number, 'pop' | 'shake'>;
  /** Captions floating up from a light. */
  bursts: PlayBurst[];
  /** Counters that a keyed element replays its one-shot motion on: the timer's glow on
   * any light turning green, the card's glow on the last. */
  glow: number;
  finale: number;
  nextKey: number;
};

export type PlayAction =
  | {
      type: 'draw';
      index: number;
      id: LightId;
      to: LightState;
      /** The light's caption in the payload ("+11.6 GB", "Out of memory"). */
      fact: string;
      /** False: draw the change without motion (first look, new request, reduced motion). */
      animate: boolean;
      /** A ready or checking model: changes make no noise. */
      quiet: boolean;
    }
  | { type: 'burst'; index: number; text: string }
  | { type: 'fxEnd'; index: number }
  | { type: 'burstEnd'; key: number }
  /** Whatever one-shot motion is left has had its time: forget it. */
  | { type: 'settle' };

export const startPlay = (states: readonly LightState[]): PlayState => ({
  shown: [...states],
  fx: {},
  bursts: [],
  glow: 0,
  finale: 0,
  nextKey: 1,
});

function withBurst(
  state: PlayState,
  index: number,
  text: string,
  tone: PlayBurst['tone'],
): PlayState {
  return {
    ...state,
    bursts: [...state.bursts, { key: state.nextKey, index, text, tone }],
    nextKey: state.nextKey + 1,
  };
}

export function playReducer(state: PlayState, action: PlayAction): PlayState {
  switch (action.type) {
    case 'draw': {
      const was = state.shown[action.index];
      let next: PlayState = {
        ...state,
        shown: state.shown.map((s, i) => (i === action.index ? action.to : s)),
      };
      if (!action.animate || was === action.to) return next;
      if (action.to === 'ok') {
        next = { ...next, fx: { ...next.fx, [action.index]: 'pop' } };
        if (action.fact && !action.quiet) {
          next = withBurst(next, action.index, action.fact, 'ok');
        }
        next = { ...next, glow: next.glow + 1 };
        if (action.id === 'earn' && !action.quiet) {
          next = { ...next, finale: next.finale + 1 };
        }
      } else if (action.to === 'bad') {
        next = { ...next, fx: { ...next.fx, [action.index]: 'shake' } };
        next = withBurst(next, action.index, action.fact || 'Failed', 'bad');
      } else if (action.to === 'held') {
        next = withBurst(next, action.index, action.fact || 'Held', 'hold');
      }
      return next;
    }
    case 'burst':
      return withBurst(state, action.index, action.text, 'ok');
    case 'fxEnd': {
      const { [action.index]: _ended, ...fx } = state.fx;
      return { ...state, fx };
    }
    case 'burstEnd':
      return {
        ...state,
        bursts: state.bursts.filter((b) => b.key !== action.key),
      };
    default:
      return { ...state, fx: {}, bursts: [] };
  }
}
