// Where a person is in the tour: which chapters they saw to the end, and what the welcome card
// on Overview should do. Pure functions; lib/tour-store.ts keeps the one copy.
//
// Kept in this browser only (localStorage), like the Overview layout: nothing is sent and the
// Mac does not know. A shipped version would keep it on the Mac with the other one-time cards
// (native/one_time_cards.py), so the Mac and the phone agree.

export const TOUR_STATE_KEY = 'bloom-tour-v1';
/** "Later" hides the welcome card this long. */
export const TOUR_LATER_MS = 24 * 60 * 60 * 1000;

export type TourWelcome = 'new' | 'started' | 'later' | 'skipped';
export type TourState = {
  /** Ids of the chapters seen to the end, in the order they were finished. By id, not by place
   * in the tour, so a chapter that joins later (the Control chapter) shifts no one's progress. */
  done: string[];
  /** new: the card shows. started: the tour was opened, so the card is finished.
   * later: the card is hidden until `laterUntil`. skipped: a new Mac's setup step was skipped,
   * so the card never shows (the tour stays under More). */
  welcome: TourWelcome;
  /** Epoch milliseconds. */
  laterUntil: number;
};

export const freshTourState = (): TourState => ({
  done: [],
  welcome: 'new',
  laterUntil: 0,
});

/**
 * The saved state, or a fresh one for nothing saved, damage or an unknown shape (the test
 * builds kept chapter numbers here: those read as a new person too). `chapters`: the ids of the
 * chapters that exist; a saved id that is not one of them is forgotten.
 */
export function readTourState(
  raw: string | null,
  chapters: readonly string[],
): TourState {
  try {
    const value: unknown = JSON.parse(raw || 'null');
    if (!value || typeof value !== 'object' || Array.isArray(value))
      return freshTourState();
    const { done, welcome, laterUntil } = value as Record<string, unknown>;
    if (
      !Array.isArray(done) ||
      !done.every((id) => typeof id === 'string') ||
      (welcome !== 'new' &&
        welcome !== 'started' &&
        welcome !== 'later' &&
        welcome !== 'skipped') ||
      typeof laterUntil !== 'number' ||
      !Number.isFinite(laterUntil)
    )
      return freshTourState();
    return {
      done: [...new Set(done as string[])].filter((id) =>
        chapters.includes(id),
      ),
      welcome,
      laterUntil,
    };
  } catch {
    return freshTourState();
  }
}

export const writeTourState = (state: TourState) =>
  JSON.stringify({
    done: state.done,
    welcome: state.welcome,
    laterUntil: state.laterUntil,
  });

/** The welcome card shows while it is new, or when "Later" has run out. */
export const welcomeWanted = (state: TourState, nowMs: number) =>
  state.welcome === 'new' ||
  (state.welcome === 'later' && nowMs >= state.laterUntil);

/** The tour was opened from anywhere: the card has done its job. */
export const withTourStarted = (state: TourState): TourState =>
  state.welcome === 'started' ? state : { ...state, welcome: 'started' };

/** "Skip for now" on the setup step: nobody asked twice, so the card never shows. */
export const withTourSkipped = (state: TourState): TourState =>
  state.welcome === 'skipped' ? state : { ...state, welcome: 'skipped' };

/** The setup step is asked while the tour has not been opened, put off or skipped: once. */
export const setupTourOffered = (state: TourState) => state.welcome === 'new';

/** "Later" on the card: hide it for a day. */
export const withWelcomeLater = (
  state: TourState,
  nowMs: number,
): TourState => ({
  ...state,
  welcome: 'later',
  laterUntil: nowMs + TOUR_LATER_MS,
});

/** A chapter was seen to the end. */
export const withChapterDone = (
  state: TourState,
  chapter: string,
): TourState =>
  state.done.includes(chapter)
    ? state
    : { ...state, done: [...state.done, chapter] };
