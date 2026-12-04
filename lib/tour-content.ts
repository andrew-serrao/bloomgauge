// The tour (Andrew Oct 16 2026: "Tour looks good", then "tour looks great", to ship by Oct 17):
// short chapters that walk through Earnings and Analysis, and the habits that make a Mac pay
// (1.62: the Full home is the status line, Totals, Your Macs, Now with its ¢/h gauge, What pays
// now, Your earning days and, in builds that have it, Reliability; tokens per hour is on
// Analysis › Activity, Andrew's pick).
// The Control chapter (redrawn Oct 21 for Control › Now as it is) walks the status light, the
// modes, the Confirm bar and Manager Switching Rules. TOUR_HELD_OUT keeps a chapter out of play.
// Every step is one piece of one screen, lit up on an example screen (the
// numbers are examples, so a new Mac's empty tiles cannot break a step), with what it means, when
// to use it, what a new Mac sees, and a closed "How it works" with the rule behind it.
//
// The words come from the approved design mock (https://claude.ai/artifact/G94Ee758MLK6nNiRpNijkV)
// and the audits of the app's text in /mnt/project-files/bloomgauge/user-enablement/. Rules for
// the text, checked by lib/tour.test.mjs:
//  - Never "ratings after 7 days" (the rating starts on day 9: 7 complete days, and the install
//    day never completes) and never "Manager picks the best model" (a new Mac's Manager runs
//    Recommended, an estimate that moves only on a clear, lasting lead).
//  - Numbers in a step are the app's own (lib/pay-zones.ts, lib/daily-earnings.ts, lib/earnings-pulse.ts,
//    lib/day-outlook.ts):
//    when one of those changes, change the step.
//  - Nothing here sends anything anywhere; the tour only reads this file and the example screens.

/** The pieces an example screen can light up (each one is a `data-t` id in tour-screens.tsx). */
export const TOUR_PIECES = [
  'dial',
  'verdict',
  'totals',
  'pays',
  'load',
  'days',
  'status',
  'modes',
  'model',
  'switch',
  'buttons',
  'lights',
  'rules',
  'more',
  'a-models',
  'a-table',
  'a-views',
  'a-network',
  'a-activity',
  'flow',
] as const;
export type TourPiece = (typeof TOUR_PIECES)[number];

/** The example screen beside a step, and its variation. */
export type TourExample =
  | { kind: 'overview' }
  | { kind: 'control'; switchText?: string; pick?: string; lights?: boolean }
  | { kind: 'rules' }
  | { kind: 'more' }
  | { kind: 'analysis'; which: 'models' | 'table' | 'views' | 'network' | 'activity' }
  | { kind: 'habits' };

/** The app screen a step explains (the ids of components/dashboard/app-navigation.tsx). */
export type TourScreenId =
  | 'overview'
  | 'now'
  | 'rule'
  | 'history'
  | 'network'
  | 'activity';

export type TourStep = {
  id: string;
  example: TourExample;
  /** Pieces to light up; 'cards' outlines every card instead (the overview of the screen). */
  focus: 'cards' | readonly TourPiece[];
  /** The screen this step is about, or null (the habits). "Tour this screen" plays these. */
  screen: TourScreenId | null;
  title: string;
  what?: string;
  /** A short numbered list instead of (or after) `what`. */
  list?: readonly string[];
  /** Finishes "Use it when …". */
  use: string;
  /** What a brand-new Mac sees (the "New Mac" line). */
  newMac?: string;
  /** The rule behind it, in the closed "How it works" row. */
  proof?: string;
  /** The same row for a build without the Guardian parts (public, for now): it must not name
   * "Keep this Mac earning" or "Why not earning?". */
  proofWithoutGuardian?: string;
};

export type TourChapter = {
  id: string;
  name: string;
  steps: readonly TourStep[];
};

/** Every chapter written, shown or not (see TOUR_HELD_OUT). */
export const ALL_TOUR_CHAPTERS: readonly TourChapter[] = [
  {
    id: 'earnings',
    name: 'Earnings',
    steps: [
      {
        id: 'cards',
        example: { kind: 'overview' },
        focus: 'cards',
        screen: 'overview',
        title: 'Four cards, four questions',
        what: 'Totals: what have I earned. Now: what am I earning right now. What pays now: which model pays best. Your earning days: how did my days go.',
        use: 'you open BloomGauge in Full view (More › Settings › View). To move, add or hide cards, use Edit layout (More › Settings › Overview layout).',
        newMac:
          'All four show from minute one. Chips say Macs like yours until your Mac has its own history.',
        proof:
          'The line above the cards says All good, or what needs a look. With two or more Macs, Your Macs lists each one. Simple view keeps a shorter glance.',
      },
      {
        id: 'dial',
        example: { kind: 'overview' },
        focus: ['dial'],
        screen: 'overview',
        title: 'Now: cents per hour',
        what: 'The big number is confirmed pay over the last 30 minutes, in cents per hour. The chart under it is the last hour.',
        use: 'you want the real rate. Darkbloom pays a request when it finishes, so the number moves in steps.',
        newMac: 'Reads 0.00¢ until the first paid job lands.',
        proof:
          'Confirmed inference credits only, no base rewards. The line at the foot adds the last hour in dollars and when the last paid job landed.',
      },
      {
        id: 'verdict',
        example: { kind: 'overview' },
        focus: ['verdict'],
        screen: 'overview',
        title: 'The word: Quiet to On fire',
        what: 'The word rates Now against your Mac’s own hours. Fair is a typical hour, Good beats 3 in 4, Great beats 9 in 10. The line beside it compares with what is usual at this hour.',
        use: 'you glance at the app. Read the word before the cents, because Quiet at 3 AM is normal.',
        newMac:
          'Rated against Macs like yours until your Mac has 24 hours serving. Chips under the word say so and count down.',
        proof:
          'Fair, Good and Great are the 50th, 75th and 90th percentile of your hours serving, and On fire is above the 99th. A rating needs 10 minutes serving.',
      },
      {
        id: 'totals',
        example: { kind: 'overview' },
        focus: ['totals'],
        screen: 'overview',
        title: 'Totals: today, the week, the balance',
        what: 'Today is confirmed pay since midnight, base rewards included, with an estimate for the end of the day. Beside it: the last 7 days, your Darkbloom balance and everything earned so far.',
        use: 'it is afternoon and you wonder if today is on track. Withdraw opens your Darkbloom account.',
        newMac: 'The end of day estimate waits for a day of records.',
        proof:
          'Estimates are not guaranteed earnings. Balance and Earned in total are your Darkbloom account’s own numbers.',
      },
      {
        id: 'pays',
        example: { kind: 'overview' },
        focus: ['pays'],
        screen: 'overview',
        title: 'What pays now',
        what: 'The model that pays best on this Mac now, in ≈¢/h, and the one you are serving. Expected pay by model shows how that moved over 1, 3, 7 or 30 days.',
        use: 'you wonder if another model would pay more. If one stays ahead of yours, open Compare models (Analysis › Models) before switching.',
        newMac: 'Fills in about 12 minutes after Darkbloom connects.',
        proof:
          'The same expected pay the Manager weighs, with a tag saying where it comes from. Macs like yours never include your own Mac and count their last 60 minutes. The bar is where most past hours landed, the darker middle where half did. An estimate, not a promise.',
      },
      {
        id: 'load',
        example: { kind: 'overview' },
        focus: ['load'],
        screen: 'overview',
        title: 'Load: is work out there?',
        what: 'Under What pays now, Load is requests waiting or running per Mac serving your model. 0.5× usual means half as busy as this hour normally is.',
        use: 'pay is low. Low pay with low load is a quiet hour. Low pay with normal load means work is not reaching your Mac.',
        newMac:
          'Load and “× usual” show at once. Usual comes from the network’s last week until your Mac has recorded a week of its own.',
        proof:
          'The load line shows only for one serving model with a fresh reading. Usual is the median for this hour over the last 7 days, from the network’s hourly counters until this Mac has recorded a week of its own.',
      },
      {
        id: 'days',
        example: { kind: 'overview' },
        focus: ['days'],
        screen: 'overview',
        title: 'Your earning days',
        what: 'A calendar that rates each day against your other days, as Quiet, Steady, Good, Great or Outstanding. Tap a day, then “Why this amount?”.',
        use: 'a day looks weak. The answer names sleep, a closed lid, battery or a stopped Darkbloom, so you fix that, not the model.',
        newMac:
          'Day 1 reads “part day”. Colours start after 7 complete days, and a countdown says “Colours in 5 days”.',
        proof:
          'Steady starts at your 25th percentile day, Good at the 50th, Great at the 75th and Outstanding at the 90th, over your last 30 complete days. Day details are kept for the last 30 days.',
      },
    ],
  },
  {
    id: 'control',
    name: 'Control',
    steps: [
      {
        id: 'status',
        example: { kind: 'control' },
        focus: ['status'],
        screen: 'now',
        title: 'One status for this Mac',
        what: 'A light and a few words say what Darkbloom is doing: Working on a request, Serving, Waiting for paid jobs, Switching, Looks stuck, Stopped or Not earning. Hover or tap it for what it means.',
        use: 'a quiet Mac worries you. Waiting for paid jobs only means no work has come in for 10 minutes.',
        newMac: 'Reads Waiting for paid jobs until the first paid job lands.',
        proof:
          'Working is a request running now. Serving is a paid job in the last 10 minutes. After 12 minutes on one request (longer on Qwen 3.5 9B and Qwen 3.8 27B) it reads Working on a long request, and Looks stuck once nothing has finished and the graphics chip is quiet. The same status shows on Overview and in the menu bar panel.',
      },
      {
        id: 'modes',
        example: { kind: 'control' },
        focus: ['modes'],
        screen: 'now',
        title: 'Three modes',
        what: 'Manual, Manager and Autopilot differ in who picks the model. Tapping one only previews it; Confirm applies it.',
        use: 'you want to change who is in charge. Manager for set and forget: it runs the recommended model, or one you choose, and recovers if it fails. Manual to run a model you chose. Autopilot only if you joined Darkbloom’s program.',
        newMac:
          'A Mac BloomGauge sets up starts on Manager, running Recommended. A Mac that already ran Darkbloom keeps the Manager off until you turn it on.',
        proof:
          'Manager runs the model expected to pay most here and switches only after another one has led for 15 minutes, at most twice an hour. On Recommended it may also try a model with no real pay yet for an hour, at most once a day; turn that off in Control › Now › Settings. A model you choose under Manager stays until you choose Recommended again. Manual never switches by itself and restores your pick if it fails. Under Autopilot, Darkbloom loads the models and BloomGauge keeps Darkbloom running.',
      },
      {
        id: 'pick',
        example: {
          kind: 'control',
          switchText: 'Run Qwen 3.8 27B. The Manager moves to it and won’t switch away. Darkbloom restarts: a few minutes without work.',
          pick: 'Qwen 3.8 27B',
        },
        focus: ['model'],
        screen: 'now',
        title: 'Pick a model',
        what: 'Each row shows what the model would pay now and its zone. Under Manager, a pick is yours: the Manager keeps it running until you choose Recommended again.',
        use: 'you want to run one model for a while; Recommended is one tap away.',
        proof:
          'Under Manual the pick stays until you change it. Two models at once earned about two thirds as much per hour as one in recent public data, about half with Gemma.',
      },
      {
        id: 'switch',
        example: {
          kind: 'control',
          switchText:
            'Run Qwen 3.8 27B. The Manager moves to it and won’t switch away. Darkbloom restarts: a few minutes without work.',
          pick: 'Qwen 3.8 27B',
        },
        focus: ['switch'],
        screen: 'now',
        title: 'The Confirm bar',
        what: 'Before anything changes, one sentence says what will happen and whether Darkbloom restarts. Confirm applies it. Cancel drops it.',
        use: 'you changed a mode or model. “Nothing restarts” is free. A restart means a few minutes without work.',
        proof:
          'A blocked change names the reason with the numbers. The app’s restart box says a restart skips about one base-reward payment; that is the typical cost measured on real restarts, not a promise.',
      },
      {
        id: 'buttons',
        example: { kind: 'control' },
        focus: ['buttons'],
        screen: 'now',
        title: 'Three buttons for trouble',
        what: 'Restart BloomGauge reopens the app while Darkbloom keeps earning. Restart Darkbloom reloads the model. Test my Mac sends one test request.',
        use: 'you are quiet and the banner does not say it is Darkbloom’s network. Try Restart Darkbloom, then Test my Mac.',
        proof:
          'Restart Darkbloom works while the Manager or Keep this Mac earning looks after the model. After 12 minutes on one request (longer on Qwen 3.5 9B and Qwen 3.8 27B, unless it looks stuck), it offers Restart now, which drops that request unpaid. Test my Mac needs a free “My machine only” key from your Darkbloom account.',
        proofWithoutGuardian:
          'Restart Darkbloom works while the Manager looks after the model. After 12 minutes on one request (longer on Qwen 3.5 9B and Qwen 3.8 27B, unless it looks stuck), it offers Restart now, which drops that request unpaid. Test my Mac needs a free “My machine only” key from your Darkbloom account.',
      },
      {
        id: 'lights',
        example: { kind: 'control', lights: true },
        focus: ['lights'],
        screen: 'now',
        title: 'Six lights for a switch',
        what: 'A switch shows six lights: Check, Restart, Loading, Network, Test and Earn. Earn is the only one that means money.',
        use: 'a switch is slow. The stuck light names the step, and tapping it shows why.',
        proof:
          'The lights live on Control, Now. A minute after a switch succeeds they fold to one line.',
      },
      {
        id: 'rules',
        example: { kind: 'rules' },
        focus: ['rules'],
        screen: 'rule',
        title: 'Manager Switching Rules',
        what: 'Off: the Manager runs Recommended alone. Custom rules: your own points per model, each with a load to switch at, a load to come back below and a hold time; a trip comes back to the model the Manager runs.',
        use: 'the replay of last week beats staying on the Manager’s model by a clear margin. Until then leave it Off. Simple view hides this page; More › Settings › View shows it.',
        proof:
          'Off is the default on a new Mac. The replay is simulated from network demand, not a promise, and every trip costs two restarts. Rules pause during a trial, under Autopilot and with three or more models.',
      },
      {
        id: 'more',
        example: { kind: 'more' },
        focus: ['more'],
        screen: 'now',
        title: 'Go to, and the rest',
        what: 'Go to, at the foot of Control › Now, opens Manager history (every switch and why) and What’s new. Manager Switching Rules has its own tab under Control. Models held at once and the key for Test my Mac sit under More. End trial and Stop Darkbloom are on the mode card.',
        use: 'you need the Mac for other work. Stop Darkbloom ends earning and turns the Manager off, and picking a model starts it again.',
        proof:
          'A timed run is 1, 4 or 8 hours for one model, then back to what ran, the Manager or Autopilot.',
      },
    ],
  },
  {
    id: 'demand-analysis',
    name: 'Analysis',
    steps: [
      {
        id: 'models',
        example: { kind: 'analysis', which: 'models' },
        focus: ['a-models'],
        screen: 'history',
        title: 'Which model pays best now',
        what: 'Every model with its load, its estimated pay now and what your Mac was paid in the period, best first. An arrow marks a load outside its usual week.',
        use: 'you are picking a model. The Model menu above opens one model’s page.',
        newMac:
          'Pay now appears about 12 minutes after Darkbloom connects. Your column fills in over days.',
        proof:
          'Pays now is the same expected pay as Overview, with its source tag, not a promise. Load is requests waiting or running per Mac serving it.',
      },
      {
        id: 'compare',
        example: { kind: 'analysis', which: 'table' },
        focus: ['a-table'],
        screen: 'history',
        title: 'Best model at each load',
        what: 'Cents per hour serving for each model at each load, for Macs like yours or your Mac. Green marks the best firm number in a row.',
        use: 'you consider a switch. Find the Right now row, then check the Usual load row to see if the winner holds.',
        newMac:
          'Macs like yours is full at minute one. Your Mac fills in over days.',
        proof:
          'A number shows at 12 readings and can win at 30. Your Mac needs 2 hours to show and 5 to win. These limits are placeholders until the Mac check.',
      },
      {
        id: 'views',
        example: { kind: 'analysis', which: 'views' },
        focus: ['a-views'],
        screen: 'history',
        title: 'One model’s page',
        what: 'Pick a model in the Model menu: its load, pay now, your pay and next hour, then its pay at each load and over time. When it pays you and every period behind it are folded below.',
        use: 'a trial is over and you want to see what happened.',
        proof:
          'One period sets the whole page. Pay now and the network’s numbers do not depend on it.',
      },
      {
        id: 'network',
        example: { kind: 'analysis', which: 'network' },
        focus: ['a-network'],
        screen: 'network',
        title: 'The network now',
        what: 'Macs online, requests running, requests and tokens, then Network demand: a row of bars for each model, the last 7 days against the 7 before.',
        use: 'you wonder if demand is growing or only busy today. Growing demand means more work for every Mac.',
        proof:
          'Network demand is built from the days this Mac has saved. The numbers above it are Darkbloom’s own.',
      },
      {
        id: 'activity',
        example: { kind: 'analysis', which: 'activity' },
        focus: ['a-activity'],
        screen: 'activity',
        title: 'Is demand reaching your Mac?',
        what: 'Your model over time: this Mac’s paid cents per hour and requests served.',
        use: 'your Mac is quiet. If Analysis › Network shows your model busy and your lines are flat, work is not reaching you.',
        newMac: 'Your Mac’s lines start with its first paid job.',
        proof:
          'Activity is in Full view. Simple view keeps Models and Network.',
      },
    ],
  },
  {
    id: 'make-it-pay',
    name: 'Make it pay',
    steps: [
      {
        id: 'habits',
        example: { kind: 'habits' },
        focus: ['flow'],
        screen: null,
        title: 'Five habits',
        list: [
          'Keep the Mac awake and plugged in, with BloomGauge opening at login.',
          'Leave the Manager on.',
          'Change one thing at a time, then read Analysis › Models.',
          'Do not chase spikes.',
          'When quiet, look for the “Darkbloom network problem” banner, then Restart Darkbloom, then Test my Mac.',
        ],
        use: 'you want the short version.',
        proof:
          'The base reward is paid only while a model is loaded, so a sleeping Mac or a stopped Darkbloom earns nothing. Spikes usually fade within about 25 minutes, and a switch costs a few minutes.',
      },
    ],
  },
];

/**
 * Chapters that are written and checked but not in this build's tour, by id. Empty since the
 * Control chapter was redrawn for the screens the app has (it was drawn for a 1.62 controls card
 * on Overview that was never built). Progress is kept by chapter id (lib/tour-state.ts), so a
 * chapter coming or going does not shift the others.
 */
export const TOUR_HELD_OUT: readonly string[] = [];

/** The chapters the tour plays, in order. */
export const TOUR_CHAPTERS: readonly TourChapter[] = ALL_TOUR_CHAPTERS.filter(
  (chapter) => !TOUR_HELD_OUT.includes(chapter.id),
);

/** The "How it works" text of a step for this build. */
export const tourProof = (step: TourStep, guardian: boolean) =>
  guardian ? step.proof : (step.proofWithoutGuardian ?? step.proof);

/** One step of the tour: chapter and step index into TOUR_CHAPTERS. */
export type TourStepRef = { chapter: number; step: number };

export const tourStepAt = ({ chapter, step }: TourStepRef): TourStep =>
  TOUR_CHAPTERS[chapter].steps[step];

/** Every step in order: the whole tour. */
export function tourFullRoute(): TourStepRef[] {
  return TOUR_CHAPTERS.flatMap((c, chapter) =>
    c.steps.map((_, step) => ({ chapter, step })),
  );
}

/** The screens that offer "Tour this screen" in this build (only Overview has the menu item). */
export const TOUR_THIS_SCREEN: readonly TourScreenId[] = [
  'overview',
  'history',
];

/** The steps about one screen, in tour order (empty: no tour for it). */
export function tourScreenRoute(screen: string): TourStepRef[] {
  return tourFullRoute().filter((ref) => tourStepAt(ref).screen === screen);
}

/** Does this screen offer "Tour this screen" in this build? */
export const tourThisScreen = (screen: string) =>
  (TOUR_THIS_SCREEN as readonly string[]).includes(screen) &&
  tourScreenRoute(screen).length > 0;

export const TOUR_TOTAL_STEPS = tourFullRoute().length;

/** The words a person reads in the whole tour: each step's title, words, list, "Use it when" and
 * New Mac line. The closed "How it works" rows are not counted. */
export function tourWordCount(): number {
  const words = (text?: string) =>
    text ? text.split(/\s+/).filter(Boolean).length : 0;
  return TOUR_CHAPTERS.flatMap((chapter) => chapter.steps).reduce(
    (sum, step) =>
      sum +
      words(step.title) +
      words(step.what) +
      (step.list ?? []).reduce((n, item) => n + words(item), 0) +
      words(step.use) +
      words(step.newMac),
    0,
  );
}

/** About how long the whole tour takes, for the setup step: its words at 225 a minute, plus
 * 8 seconds a step to look at the picture and press Next. Worked out from the text, so a longer
 * tour says so. */
export const TOUR_MINUTES = Math.max(
  1,
  Math.round(tourWordCount() / 225 + (TOUR_TOTAL_STEPS * 8) / 60),
);

const COUNT_WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six'];
/** "Three short chapters": the chapters this build plays, counted in words. */
const SHORT_CHAPTERS = `${COUNT_WORDS[TOUR_CHAPTERS.length] ?? TOUR_CHAPTERS.length} short ${
  TOUR_CHAPTERS.length === 1 ? 'chapter' : 'chapters'
}`;
const HAS_CONTROL = TOUR_CHAPTERS.some((chapter) => chapter.id === 'control');

/** The words around the tour: its entry points and its sheet. */
export const tourText = {
  title: 'Tour',
  /** The More hub row. */
  rowDetail: `${SHORT_CHAPTERS} on what each tile means.`,
  rowProgress: (done: number, total: number) =>
    `${done} of ${total} chapters done.`,
  /** A chapter's size, on the setup step. */
  steps: (count: number) => (count === 1 ? '1 step' : `${count} steps`),
  /** The ⋯ menu on My Macs (EarningsLayout's TourMenuItem), and the sheet's heading when it
   * plays one screen's steps. */
  thisScreen: 'Tour this screen',
  /** The card on Overview. */
  cardWaiting: 'While you wait',
  cardAny: 'Tour',
  cardTitle: 'Take the tour',
  cardBody: `${SHORT_CHAPTERS} on what each tile means and what to do when it is quiet. Skip any.`,
  start: 'Start',
  later: 'Later',
  back: 'Back',
  next: 'Next',
  done: 'Done',
  whenToUse: 'Use it when',
  newMac: 'New Mac',
  howItWorks: 'How it works',
  exampleNote: 'Example numbers',
  /** The step in first-launch setup (first-launch.tsx), shown to a new Mac before the setup
   * screens: recommended, with a plain Skip. Skipping hides the welcome card for good. */
  setupEyebrow: 'Recommended',
  setupTitle: 'Take a quick tour first.',
  setupBody: HAS_CONTROL
    ? 'It walks through each screen with example numbers: what every tile means, what each mode and button does, and when to use them.'
    : 'It walks through the screens with example numbers: what every tile means and when to use it.',
  setupTime: `About ${TOUR_MINUTES} minutes in all. Stop any time.`,
  setupStart: 'Start the tour',
  setupSkip: 'Skip for now',
  setupNote: 'If you skip it, it stays under More → Tour.',
} as const;
