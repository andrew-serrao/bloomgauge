// "What's changed": a one-time card at the top of Control → Now after an
// update. Dismissal is saved on the Mac (GET/POST /api/whats-changed, native/
// whats_changed.py) so the Mac and phone agree, and in this browser as a fallback.

/** Bump this id (not the app version) when the card gets new content. Updates install
 * silently, so this card is where people learn what changed (Guardian, Oct 2026). Every
 * release needs its own: while an older card is still open on a Mac, the release banner
 * steps aside for it (lib/release-notes.ts releaseBanner), so a release without a new id
 * would never be announced there. */
export const whatsChangedId = 'paid-build-2026-11';
/** The cards before this one, newest first: 1.65.8's (fewer stuck models, no Terminal needed), 1.65.7's (Manager switches no longer wait forever), 1.65.6's (the Activity log shows how the Manager runs), 1.65.5's (Sandbox pay kept apart, real Macs-like-yours ranges, graded Manager moves), 1.65.4's (one clear Manager, near-live shared pay, your own agent), 1.65.3's (switches wait out the cache limit, Rules stay reachable under Autopilot), 1.65.2's (the Manager runs Recommended or your pick), 1.65.1's (real pay from more Macs like yours, a fuller activity log), 1.65's (one expected pay figure, your own levels, the activity log), 1.64.1's (the Manager turns on from Manual again), 1.64's (faster Manager switches, near-zero pay alerts, a fleet view), 1.63's (expected pay by model, network demand), 1.62's (three tabs, the menu bar, the phone), 1.61.2's (the tour), 1.61's (Control, the switch card, Analysis), 1.59's
 * (Manual · Manager · Autopilot), 1.58's
 * (switch rules Off · Manager · Custom), beta 57's (switching off, one earnings scale),
 * beta 56's (simpler layout), beta 55's (lighter dashboard), beta 53's (quiet models) and beta
 * 52's (Switch rules). A Mac that skipped one or never closed its card sees its privacy lines
 * (previousNotes) after the new one, unless it was set up with those changes
 * (showPreviousChanges). */
export const previousChangedIds = [
  'fewer-stuck-2026-11',
  'held-switch-2026-11',
  'manager-use-2026-11',
  'sandbox-pay-2026-11',
  'one-manager-2026-10',
  'cache-wait-2026-10',
  'recommended-2026-10',
  'shared-pay-2026-10',
  'expected-pay-2026-10',
  'manager-turn-on-2026-10',
  'fleet-switch-2026-10',
  'pay-demand-2026-10',
  'new-home-2026-10',
  'tour-2026-10',
  'control-analysis-2026-10',
  'models-modes-2026-10',
  'rules-off-2026-10',
  'steady-pulse-2026-10',
  'simpler-layout-2026-10',
  'lighter-dashboard-2026-10',
  'quiet-models-2026-10',
  'switch-rules-2026-10',
] as const;
/** The card before this one (beta 47–48: Keep this Mac earning, power alerts, Why not
 * earning?). A Mac that used an earlier version and never closed it still gets its sections,
 * after the new one: Guardian's one-time Mac notice sends Manual Macs to it for Keep this Mac
 * earning (native/guardian_modes.py NOTICE_NOTE). */
export const earlierChangedId = 'keep-earning-2026-10';
/** The version that first shipped each card. A Mac that finished setup on that version or a
 * later one had those changes from the start, so the card isn't news to it (a new install
 * gets the card from its first update on, native/whats_changed.py). Add a card once its
 * release version is known; the earlier card always needs one.
 * Beta 56 locked at 1.36.75 (BK Release prep, Oct 8; never published, its changes ship in 57).
 * Beta 57 locked at 1.36.76 (BK Release prep, Oct 9).
 * Release 58 locked at 1.58.0 (BK Release prep, Oct 10; from 58 the version carries the release number).
 * Release 59 locked at 1.59.0 (BK Release prep, Oct 14).
 * Release 61 locked at 1.61.0 (cloud release prep, Oct 16; 1.59.1 and 1.60 were never published).
 * The tour's card ('tour-2026-10') shipped in 1.61.2 (cloud coordinator, Oct 16).
 * Release 62 locked at 1.62.0 (cloud release prep, Oct 19).
 * Release 63 locked at 1.63.0 (cloud release prep, Oct 22; Andrew asked for its card).
 * Release 64 locked at 1.64.0 (cloud release prep, Oct 24; Andrew chose a card so Macs with 1.63's still open hear of it).
 * Release 64.1 locked at 1.64.1 (cloud thread, Oct 24-25).
 * Release 65 locked at 1.65.0 (cloud release prep, Oct 28; Andrew OK'd the words).
 * Release 65.1 locked at 1.65.1 (cloud release prep, Oct 28).
 * Release 65.2 locked at 1.65.2 (cloud release prep, Oct 29; Andrew OK'd the words).
 * Release 65.3 locked at 1.65.3 (release prep, Oct 29; card words follow the notes Andrew approved).
 * Release 65.4 locked at 1.65.4 (release prep, Oct 30; card words follow the notes Andrew approved).
 * Release 65.5 locked at 1.65.5 (cloud release prep, Nov 2).
 * Release 65.6 locked at 1.65.6 (cloud release prep, Nov 3).
 * Release 65.7 locked at 1.65.7 (release prep, Nov 4).
 * Release 65.8 locked at 1.65.8 (cloud release prep, Nov 18).
 * Release 65.9 locked at 1.65.9 (cloud release prep, Nov 25). */
export const changedSince: Record<string, string> = {
  'keep-earning-2026-10': '1.36.64',
  'switch-rules-2026-10': '1.36.71',
  'quiet-models-2026-10': '1.36.72',
  'lighter-dashboard-2026-10': '1.36.74',
  'simpler-layout-2026-10': '1.36.75',
  'steady-pulse-2026-10': '1.36.76',
  'rules-off-2026-10': '1.58.0',
  'models-modes-2026-10': '1.59.0',
  'control-analysis-2026-10': '1.61.0',
  'tour-2026-10': '1.61.2',
  'new-home-2026-10': '1.62.0',
  'pay-demand-2026-10': '1.63.0',
  'fleet-switch-2026-10': '1.64.0',
  'manager-turn-on-2026-10': '1.64.1',
  'expected-pay-2026-10': '1.65.0',
  'shared-pay-2026-10': '1.65.1',
  'recommended-2026-10': '1.65.2',
  'cache-wait-2026-10': '1.65.3',
  'one-manager-2026-10': '1.65.4',
  'sandbox-pay-2026-11': '1.65.5',
  'manager-use-2026-11': '1.65.6',
  'held-switch-2026-11': '1.65.7',
  'fewer-stuck-2026-11': '1.65.8',
  'paid-build-2026-11': '1.65.9',
};
export const whatsChangedLocalKey = 'bloom-whats-changed-seen-v1';
export const WHATS_CHANGED_EVENT = 'bloom-show-whats-changed';
/** Keys an earlier version leaves in this browser (release notes, first-On explainer). */
export const earlierUseKeys = [
  'bloom-release-notes-seen-v1',
  'bloom-optimizer-intro-seen-v1',
];

// Pass 3 (DESIGN.md §6): release notes have one name, What's new; the card keeps its id.
export const whatsChangedTitle = 'What’s new in BloomGauge';

export type ChangeSection = { heading: string; items: string[] };

/** Who chooses the model on this Mac, from GET /api/optimizer/control's `keepEarning`
 * part (only builds with Keep this Mac earning have it): 'manager', 'manual', 'schedule',
 * 'autopilot' or 'stopped'; null when unknown. */
export function keepEarningScope(control: unknown): string | null {
  const view =
    control && typeof control === 'object' && !Array.isArray(control)
      ? (control as Record<string, unknown>).keepEarning
      : null;
  const scope =
    view && typeof view === 'object' && !Array.isArray(view)
      ? (view as Record<string, unknown>).scope
      : null;
  return typeof scope === 'string' && scope.length <= 20 ? scope : null;
}

/** With the Manager off (Manual), the change people will notice: their Mac now gets reloads
 * and restarts they didn't ask for. It names the setting and where to turn it off. */
export const manualChanges: ChangeSection = {
  heading: 'BloomGauge now keeps your model running',
  items: [
    'BloomGauge now keeps your chosen model running: it reloads it after Darkbloom unloads it for idleness (unless you set your own idle time in Darkbloom) and restarts Darkbloom when it stops serving (at most a few times a day).',
    'Your model choice doesn’t change. A stop you make is left alone, and while Darkbloom Autopilot is on, BloomGauge sends no model commands.',
    'Turn this off in Control → Now → Keep this Mac earning.',
  ],
};

/** Beta 57: one money scale for the Pulse (Andrew, Oct 7: "the same readout at 2am"), the same
 * zone words everywhere, Darkbloom outages said plainly, Guardian's stall fix. Plain words, no $
 * figures; the glossary test bans a few words here (see lib/whats-changed.test.mjs). */
export const steadyPulseChanges: ChangeSection = {
  heading: 'Switching off by default, one earnings scale',
  items: [
    // Beta 57 (Andrew, Oct 8: Darkbloom's Autopilot floor; BK Release's review, Oct 9): the one
    // place every updated Mac hears that switching stopped.
    'Model switching is now off by default; the Manager keeps your model running. Turn it back on, or join Darkbloom’s Autopilot, on Control → Now. Saved switch rules keep running.',
    'Now ¢/h has one fixed scale for your Mac, from its last 7 days on every model, so the same ¢/h reads the same at any hour and on any model. The hour graph uses the same scale and marks the rare moments above it.',
    'The meter uses Model demand’s words and colours: Fair, Good and Great on your Mac’s own scale, and On fire above its best hours. How now compares with normal for this time of day is the line under it.',
    'Manager’s rule marks its zones on the same scale, so Fair, Good and Great mean one thing everywhere.',
    'When Darkbloom’s earnings feed stops answering, BloomGauge says it’s on Darkbloom’s side and doesn’t send a problem report for it.',
    'Fewer needless restarts when a request stalls, and plainer model names.',
  ],
};

/** Beta 58: switch rules Off · Manager · Custom rules (Off when nothing is saved; Andrew,
 * Oct 8: switching is opt-in), Darkbloom's Autopilot floor on enrolled Macs, the old
 * strategies gone, Guardian's two fixes. Few words (Andrew, Oct 8: "way too wordy"). */
export const rulesOffChanges: ChangeSection = {
  heading: 'Switch rules: Off, Manager or Custom',
  items: [
    'Switch rules are now Off, Manager or Custom rules, in Control → Manager’s rule. Off is the default; saved rules keep running, and Only my rules is now Custom rules.',
    'With Darkbloom’s Autopilot on, Control → Now shows Darkbloom’s floor (estimated) and whether this Mac qualifies so far.',
    'Pair tests and the other old strategies are gone.',
    'BloomGauge spots sudden Darkbloom-wide drops sooner and waits them out instead of restarting your Mac. Autopilot Macs that Darkbloom restarts itself get BloomGauge’s recovery steps too.',
  ],
};

/** 1.59: Control → Now's three modes (Manual · Manager · Autopilot; Andrew approved the mockup
 * Oct 9 09:4x), Manual's several models with a memory warning, and a pinned model becoming
 * Manual (Optimizer.pin_to_manual). Andrew OK'd these words Oct 9 14:1x. */
export const modesChanges: ChangeSection = {
  heading: 'Models: Manual, Manager or Autopilot',
  items: [
    'Control → Now has three modes: Manual (you pick the models), Manager (keeps the best model running) or Autopilot (Darkbloom manages which models are loaded).',
    'Manual can run several models at once and warns you when they won’t all fit in memory.',
    'If you had a model pinned, this Mac is now in Manual with that model.',
  ],
};

/** 1.62: three tabs (Earnings, Control, Analysis) with Overview as home, Analysis in three parts,
 * the menu bar panel, Set up on your phone, and the rename; the redesign adds ¢/h everywhere and
 * Notifications in Settings (Andrew, Oct 20: the home itself stays as it was, tokens gauge
 * included). Few words (Andrew, Oct 14: minimal wording on every screen); the bundled release
 * notes carry the rest. The release banner steps aside for this card, so for a Mac that never
 * closed 1.61.2's card it is the only notice of the news. The phone link is turned on by the
 * user, so there is no privacy line. */
export const newHomeChanges: ChangeSection = {
  heading: 'A new home, menu bar and phone setup',
  items: [
    'Three tabs now: Earnings, Control and Analysis. Earnings opens on Overview. Analysis has Models, Network and Activity.',
    'The flower in the menu bar opens a small panel with your earnings and quick controls.',
    'Set up on your phone: a button at the top until you have, with a private link or Tailscale.',
    'Manager Switching Rules: Standard (was Manager) now switches on pay now. Set Off to stop it.',
    'A request running a long time shows “Working on a long request”, with Force restart.',
    'Every rate is in ¢/h.',
    'Notifications moved to More → Settings, with Demand watch.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.9: when the Manager's list has a model build Darkbloom paid nothing for this week but not
 * the build of that model that pays, Control and Pays now say so, with how to add it; Pays now
 * marks models outside the list (#248, a tester's list Nov 20). Display only: the Manager is
 * unchanged. Few words (Andrew, Oct 14); the bundled release notes carry the rest. No privacy
 * line: nothing new is sent. */
export const paidBuildChanges: ChangeSection = {
  heading: 'See when a paying model is missing from your Manager list',
  items: [
    'If your Manager list has a model build that pays nothing but not the build that pays, Control and Pays now say so and show how to add it.',
    'Pays now marks models the Manager can’t choose with “not in your Manager list”.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.8: Darkbloom starts and models download from the app or the menu bar, no Terminal needed;
 * the Manager moves off a model that can't load and never picks a build Darkbloom paid nothing for
 * in the last 7 days. Few words (Andrew, Oct 14: minimal wording on every screen); the bundled
 * release notes carry the rest. The release banner steps aside for an older open card, so this
 * card has its own id. No privacy line: nothing new is sent. */
export const fewerStuckChanges: ChangeSection = {
  heading: 'Fewer stuck models, no Terminal needed',
  items: [
    'Start Darkbloom and download models from the app or the menu bar. No Terminal needed.',
    'The Manager moves off a model that can’t load, and never picks a model build Darkbloom paid nothing for in the last 7 days.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.7: a Manager switch held while Darkbloom works on a request says until when, retries on time, and goes
 * ahead after 30 minutes without dropping a paid request (#234). Few words (Andrew, Oct 14:
 * minimal wording on every screen); the bundled release notes carry the rest. The release banner
 * steps aside for an older open card, so this card has its own id. No privacy line: nothing new
 * is sent. */
export const heldSwitchChanges: ChangeSection = {
  heading: 'Manager switches no longer wait forever',
  items: [
    'When a Manager switch waits for Darkbloom to finish a request, Control now says until when, and each retry goes on time.',
    'After 30 minutes the switch goes ahead. Requests already running still finish and get paid.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.6: how the Manager runs, in the Activity log and in detailed usage data (#231). Few
 * words (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry the
 * rest. The release banner steps aside for an older open card, so this card has its own id. The
 * privacy line is the Manager use that Share detailed usage data now sends (#231; storefront #65). */
export const managerUseChanges: ChangeSection = {
  heading: 'The Activity log shows how the Manager runs',
  items: [
    'The Activity log adds a line each time the way this Mac runs changes, and a warning when a model that failed to load is held back.',
    'Detailed usage data now also sends how many minutes each hour the Manager ran the best model, your pick, Manual or paused, and each change between them. Turn it off any time in More → Settings → Privacy.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.5: Sandbox and other non-job pay kept out of model pay (#216), Macs like yours ranges
 * from those Macs' real 3-hour low and high (#227), and each Manager move graded (#220). Few words
 * (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry the rest. The
 * release banner steps aside for an older open card, so this card has its own id. The privacy line
 * is the move grade that Share detailed usage data now sends (#220; storefront #57). */
export const sandboxPayChanges: ChangeSection = {
  heading: 'Sandbox pay kept apart, real Macs-like-yours ranges, and graded Manager moves',
  items: [
    'Darkbloom Sandbox pay and other pay that isn’t a model job no longer count as pay for any model. Your earning days show them on their own.',
    'Macs like yours ranges now come from those Macs’ real 3-hour low and high.',
    'Detailed usage data now also sends a grade for each move the Manager makes on its own: the two models, what this Mac was paid after it, and what staying would have paid. Turn it off any time in More → Settings → Privacy.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.4: one clear Manager (one target, one status), near-live pay from Macs like yours, a
 * built-in MCP server for your own agent, totals that say when hours are missing, the advisor's
 * call and an Accuracy card. Few words (Andrew, Oct 14: minimal wording on every screen); the
 * bundled release notes carry the rest. The release banner steps aside for an older open card, so
 * this card has its own id. No privacy line of its own; 1.65.2's week-before line follows it for
 * a Mac that skipped 1.65.2. */
export const oneManagerChanges: ChangeSection = {
  heading: 'One clear Manager, near-live shared pay, and connect your own agent',
  items: [
    'The Manager shows one model it is aiming for and one status, and says which better-paying models it isn’t weighing, and why.',
    'Pay from Macs like yours arrives within minutes, and totals say when BloomGauge missed some hours.',
    'Claude, Cursor and similar tools can read BloomGauge through its built-in MCP server. They make changes only if you turn that on in More → Settings.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.3: a model switch waits out macOS's one-a-minute file cache limit instead of failing
 * (#191), and Rules, Manual and Manager stay reachable under Autopilot (#192). Few words (Andrew,
 * Oct 14: minimal wording on every screen); the bundled release notes carry the rest. The release
 * banner steps aside for an older open card, so this card has its own id. No privacy line of its
 * own; 1.65.2's week-before line follows it for a Mac that skipped 1.65.2. */
export const cacheWaitChanges: ChangeSection = {
  heading: 'Switches wait out the cache limit, and Rules stay reachable under Autopilot',
  items: [
    'A model switch that needs to clear the macOS file cache twice within a minute now waits out the minute and carries on, instead of failing.',
    'With Autopilot on, Control keeps its full layout: Rules opens, and Manual and Manager each offer to turn off Autopilot first.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.2: the Manager runs Recommended or your pick, each pay figure says where it comes from,
 * expected pay by model over time, Autopilot in shadow mode, the Worth running? card. Few words
 * (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry the rest. The
 * release banner steps aside for an older open card, so this card has its own id. The privacy line
 * is Share detailed usage data's week before (#170). Andrew OK'd the words (Oct 29). */
export const recommendedChanges: ChangeSection = {
  heading: 'The Manager runs Recommended or your pick',
  items: [
    'The Manager now runs Recommended, the model expected to pay best on this Mac now, or one model you pick. A model you had chosen stays your pick.',
    'Each pay figure now says where it comes from, and Overview shows expected pay by model over time.',
    'Autopilot runs in shadow mode for now: it watches and changes no models.',
    'Detailed usage data now also sends this Mac’s hourly summaries from the 7 days before. Turn it off any time in More → Settings → Privacy.',
    'More → This Mac has a new Worth running? card: this Mac’s last 24 hours of pay minus its measured power cost at your electricity rate.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65.1: Macs like yours priced from real pay (same chip, groups of 3+), the tap sentence says
 * which, and the Activity log records the owner's own requests without the 15 s poll. Few words
 * (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry the rest. The
 * release banner steps aside for an older open card, so this card has its own id. No privacy line
 * of its own; 1.65's detailed usage line follows it for a Mac that skipped 1.65.0. */
export const sharedPayChanges: ChangeSection = {
  heading: 'Real pay from more Macs like yours, and a fuller activity log',
  items: [
    'For a model your Mac hasn’t served lately, expected pay now uses what Macs with your chip were really paid once 3 or more of them share it, instead of list price.',
    'The Activity log now shows the controls you use, such as changing model, the Manager on and off, and your pay levels.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.65: one expected pay figure per model, the owner's own levels, live picks, the no-model and
 * network-low alerts, Pause on battery, the Activity log. Few words (Andrew, Oct 14: minimal
 * wording on every screen); the bundled release notes carry the rest. The release banner steps
 * aside for an older open card, so this card has its own id. The privacy line is Share detailed
 * usage data (lib/activity-sharing.ts): new, pseudonymous, on by default for every Mac (Andrew,
 * Oct 28), with a one-time notice on Overview. Wording is a proposal until Andrew's OK. */
export const expectedPayChanges: ChangeSection = {
  heading: 'One expected pay figure, your own levels and an activity log',
  items: [
    'Each model now has one expected pay figure for your Mac, with a range. Pays now, by model ranks them, best first.',
    'Fair, Good and Great follow levels you set: use Set levels on the Model demand card.',
    'Picking another model now switches live, without restarting Darkbloom.',
    'New alerts when no model is loaded and when network demand is low. Pause on battery is a new switch, off by default.',
    'Detailed usage data is now on: a pseudonymous log of this Mac’s work and pay that makes BloomGauge better for everyone, you included. Turn it off any time in More → Settings → Privacy.',
    'More → Help → Activity log shows what BloomGauge did on this Mac. The full list is in More → Help → What’s new.',
  ],
};

/** 1.64.1: the Manager turns on from Manual again, a turn-on that cannot finish says why, a
 * long Qwen request is left to finish, a long request reads "Working on a long request" and
 * "Looks stuck" only once it is proven hung, cache cleanup tells the truth. Few words (Andrew, Oct 14:
 * minimal wording on every screen); the bundled release notes carry the rest. The release banner
 * steps aside for an older open card, so this card has its own id (Andrew, Oct 24). No privacy
 * line: nothing here touches anonymous usage data. Wording is a proposal until Andrew's OK on
 * the test build. */
export const turnOnChanges: ChangeSection = {
  heading: 'Manager turn-on fixed, and long requests left to finish',
  items: [
    'The Manager now turns on from Manual while Darkbloom is serving. It no longer drops back to Manual after about 10 minutes.',
    'If a turn-on cannot finish, Control says why and what to do next.',
    'The Manager lets a long Qwen request finish before it moves to another model, for up to 30 minutes.',
    'A long request reads “Working on a long request”. “Looks stuck” is kept for one that has made no progress.',
    'Cache cleanup now says what really happened, and a crashed cleanup no longer blocks the next one.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.64: the Manager's live switch, near-zero pay jobs, Next hr for every model, the fleet view.
 * Few words (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry
 * the rest. The release banner steps aside for an older open card, so this card has its own id
 * (Andrew, Oct 24). The privacy line is the pay summary news (part of anonymous usage data,
 * one switch): it now carries each model's first-token times. */
export const fleetChanges: ChangeSection = {
  heading: 'Faster Manager switches, near-zero pay alerts and a fleet view',
  items: [
    'The Manager now moves between models without restarting Darkbloom, so there is almost no gap in earning.',
    'Overview shows the share of near-zero pay jobs, and alerts you when a wave arrives.',
    'Next hr estimates now cover every model. Analysis › Network shows a Macs like yours bar.',
    'My Macs finds Macs on your Tailscale network, with a fleet view for hundreds.',
    'If anonymous usage data is on, the weekly pay summary now also carries each model’s first-token times. One switch, in More → Settings → Privacy.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.63: Expected pay by model with its windows, the Network demand card by model, the measured
 * margin on Standard, Export my data. Few words (Andrew, Oct 14: minimal wording on every
 * screen); the bundled release notes carry the rest. The release banner steps aside for this
 * card, so for a Mac that never closed 1.62's card it is the only notice of the news. The last
 * line is privacy news: the weekly pay summary (part of anonymous usage data, one switch)
 * sends more, so it is said here, in the Mac's own words. */
export const payDemandChanges: ChangeSection = {
  heading: 'Expected pay by model, network demand and a steadier Manager',
  items: [
    'Expected pay by model has 1 d, 3 d, 7 d and 30 d under the graph, on Overview, Analysis and Control.',
    'Analysis › Network shows a row of bars for each model.',
    'Standard measures its margin for estimate error on your Mac.',
    'More › Help has Export my data: your daily earnings by model as a CSV file.',
    'If anonymous usage data is on, the weekly pay summary now also splits each model’s pay by demand level, and says which minutes counted and which Darkbloom version you run. One switch, in More → Settings → Privacy.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.61.2: the tour (More → Tour; Overview's welcome card; a recommended step in a new Mac's
 * setup) and a first week that says what is still learning. Few words (Andrew, Oct 14: minimal
 * wording on every screen). An updating Mac has long finished its first week, so the second line
 * is for the record; the pointer to the full list is last, as in 1.61's card. The release banner
 * steps aside for this card, so it is the only notice of the tour for a Mac that never closed 1.61's. */
export const tourChanges: ChangeSection = {
  heading: 'A tour of BloomGauge',
  items: [
    'More → Tour walks through Earnings, Demand and Analysis with example numbers: what each tile means and what to do when earnings drop.',
    'A new Mac now shows what it is still learning in its first week.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** 1.61: Models is now Control, the live switch card, History is now Analysis. Few words
 * (Andrew, Oct 14: minimal wording on every screen); the bundled release notes carry the rest.
 * The release banner steps aside for this card, so for a Mac that never closed 1.59's card it
 * is the only notice of the news in Control and Analysis. */
export const controlChanges: ChangeSection = {
  heading: 'Control, switch card and Analysis',
  items: [
    'Models is now Control. Restart BloomGauge, Restart Darkbloom and Test my Mac are at the top of Control → Now, on your phone too.',
    'Control → Now shows each model switch step by step, and says why one failed.',
    'History is now Analysis. It opens on Compare by load: pay per warm hour for each model at each level of demand.',
    'The full list is in More → Help → What’s new.',
  ],
};

/** What each earlier card still says to a Mac that missed it (previousChangedIds): only its
 * privacy and usage-data news, word for word, so an updating Mac still hears of those. The
 * rest of those cards is old news and was cut (Andrew, Oct 8: "hide detail that's
 * unnecessary"). */
export const previousNotes: Record<
  (typeof previousChangedIds)[number],
  readonly string[]
> = {
  // 1.65.8 (fewer stuck models, no Terminal needed): nothing about privacy.
  'fewer-stuck-2026-11': [],
  // 1.65.7 (Manager switches no longer wait forever): nothing about privacy.
  'held-switch-2026-11': [],
  // 1.65.6 (how the Manager runs): its Manager-use line, word for word.
  'manager-use-2026-11': [
    'Detailed usage data now also sends how many minutes each hour the Manager ran the best model, your pick, Manual or paused, and each change between them. Turn it off any time in More → Settings → Privacy.',
  ],
  // 1.65.5 (Sandbox pay kept apart, real ranges, graded moves): its move-grade line, word for word.
  'sandbox-pay-2026-11': [
    'Detailed usage data now also sends a grade for each move the Manager makes on its own: the two models, what this Mac was paid after it, and what staying would have paid. Turn it off any time in More → Settings → Privacy.',
  ],
  // 1.65.4 (one clear Manager, near-live shared pay, your own agent): nothing about privacy.
  'one-manager-2026-10': [],
  // 1.65.3 (switches wait out the cache limit, Rules stay reachable under Autopilot): nothing about privacy.
  'cache-wait-2026-10': [],
  // 1.65.2 (the Manager runs Recommended or your pick): its detailed usage line, word for word.
  'recommended-2026-10': [
    'Detailed usage data now also sends this Mac’s hourly summaries from the 7 days before. Turn it off any time in More → Settings → Privacy.',
  ],
  // 1.65.1 (real pay from more Macs like yours, a fuller activity log): nothing about privacy.
  'shared-pay-2026-10': [],
  // 1.65 (one expected pay figure, your own levels, the activity log): its detailed usage line, word for word.
  'expected-pay-2026-10': [
    'Detailed usage data is now on: a pseudonymous log of this Mac’s work and pay that makes BloomGauge better for everyone, you included. Turn it off any time in More → Settings → Privacy.',
  ],
  // 1.64.1 (the Manager turns on from Manual again): nothing about privacy.
  'manager-turn-on-2026-10': [],
  // 1.64 (faster Manager switches, near-zero pay alerts, a fleet view): its pay summary line, word for word.
  'fleet-switch-2026-10': [
    'If anonymous usage data is on, the weekly pay summary now also carries each model’s first-token times. One switch, in More → Settings → Privacy.',
  ],
  // 1.63 (expected pay by model, network demand): its pay summary line, word for word.
  'pay-demand-2026-10': [
    'If anonymous usage data is on, the weekly pay summary now also splits each model’s pay by demand level, and says which minutes counted and which Darkbloom version you run. One switch, in More → Settings → Privacy.',
  ],
  // 1.62 (three tabs, the menu bar, the phone): nothing about privacy.
  'new-home-2026-10': [],
  // 1.61.2 (the tour, the first week): nothing about privacy.
  'tour-2026-10': [],
  // 1.61 (Control, the switch card, Analysis): nothing about privacy.
  'control-analysis-2026-10': [],
  // 1.59 (Manual · Manager · Autopilot): nothing about privacy.
  'models-modes-2026-10': [],
  // 1.58 (switch rules Off · Manager · Custom): nothing about privacy.
  'rules-off-2026-10': [],
  // Beta 57 (switching off, one earnings scale): nothing about privacy.
  'steady-pulse-2026-10': [],
  // Beta 56 (simpler layout): Andrew's words (Oct 6 20:2x).
  'simpler-layout-2026-10': [
    'Privacy switches are now in one place: More → Settings → Privacy. The Stay in touch box is gone; to reach us, ask in Slack.',
  ],
  // Beta 55 (lighter dashboard).
  'lighter-dashboard-2026-10': [
    'Anonymous usage data now includes daily reliability counts (how often this Mac was online, able to serve, and serving, per model). One switch, in More → Settings.',
  ],
  // Beta 53 (idle spells): nothing about privacy.
  'quiet-models-2026-10': [],
  // Beta 52 (switch rules).
  'switch-rules-2026-10': [
    'Anonymous usage data now also improves BloomGauge’s estimates. It’s one switch, in More → Settings.',
  ],
};
export const privacyHeading = 'Privacy and usage data';

/** The card's sections for this Mac: what's new now; then, in one section, the privacy and
 * usage-data lines of each earlier card it skipped or never closed (`previous`, from
 * showPreviousChanges, newest first); then, only for a Mac with the Manager off that never closed
 * the beta 47–48 card (`earlier`), what Keep this Mac earning does and where to turn it off
 * (Guardian's one-time Mac notice points there). `why`: kept for the call site; that card's
 * other sections were cut with the old news. */
export const whatsChangedSections = (
  scope: string | null,
  _why = false,
  earlier = false,
  previous: readonly string[] = [],
): ChangeSection[] => {
  const notes = previousChangedIds
    .filter((id) => previous.includes(id))
    .flatMap((id) => previousNotes[id]);
  return [
    paidBuildChanges,
    ...(notes.length ? [{ heading: privacyHeading, items: notes }] : []),
    ...(earlier && scope !== 'manager' ? [manualChanges] : []),
  ];
};

const version = /^\d{1,3}\.\d{1,3}\.\d{1,4}$/;
const versionParts = (v: string) => v.split('.').map(Number);

/** Whether a card's changes came after this Mac finished setup: true unless both versions are
 * known and the card shipped in the setup version or an earlier one (compared by number, so
 * 1.36.9 is before 1.36.64). */
export function newSinceSetup(
  id: string,
  setupVersion: string | null | undefined,
): boolean {
  const shipped = changedSince[id];
  if (!shipped || !setupVersion || !version.test(setupVersion)) return true;
  const a = versionParts(setupVersion);
  const b = versionParts(shipped);
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] < b[i];
  return false;
}

/** Whether the card shows the earlier card's sections too: a Mac that used an earlier version
 * (not a new install) and never closed that card, on the Mac or in this browser, and wasn't
 * set up with those changes already. */
export function showEarlierChanges(
  server: WhatsChangedStatus | null,
  localSeen: string[],
): boolean {
  if (localSeen.includes(earlierChangedId)) return false;
  if (server?.available)
    return (
      server.returning === true &&
      !server.seen.includes(earlierChangedId) &&
      newSinceSetup(earlierChangedId, server.setupVersion)
    );
  return false;
}

/** Which earlier cards' sections the card shows too (newest first): each card a Mac that used
 * an earlier version never closed, on the Mac or in this browser, and wasn't set up on the
 * version that shipped it or a later one. Empty for a new install or without the Mac. */
export function showPreviousChanges(
  server: WhatsChangedStatus | null,
  localSeen: string[],
): string[] {
  if (!server?.available || server.returning !== true) return [];
  return previousChangedIds.filter(
    (id) =>
      !localSeen.includes(id) &&
      !server.seen.includes(id) &&
      newSinceSetup(id, server.setupVersion),
  );
}

export const slackUrl = 'https://darkbloom.slack.com/archives/C0C4HC8HZLN';

export type WhatsChangedStatus = {
  available: boolean;
  returning: boolean | null;
  seen: string[];
  /** The version this Mac finished setup on; null or absent for older installs. */
  setupVersion?: string | null;
};

const note = /^[a-z0-9][a-z0-9.-]{0,63}$/;

export function validWhatsChangedStatus(v: unknown): v is WhatsChangedStatus {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (
    typeof r.available === 'boolean' &&
    (r.returning === null || typeof r.returning === 'boolean') &&
    Array.isArray(r.seen) &&
    r.seen.every((id) => typeof id === 'string' && note.test(id)) &&
    (r.setupVersion == null ||
      (typeof r.setupVersion === 'string' && version.test(r.setupVersion)))
  );
}

export function readLocalSeen(raw: string | null): string[] {
  try {
    const value: unknown = JSON.parse(raw || '[]');
    return Array.isArray(value)
      ? value
          .filter((id): id is string => typeof id === 'string' && note.test(id))
          .slice(-16)
      : [];
  } catch {
    return [];
  }
}

export function markLocalSeen(raw: string | null, id: string): string {
  return JSON.stringify([...new Set([...readLocalSeen(raw), id])].slice(-16));
}

/**
 * Show the card automatically only to people who used an earlier version and
 * haven't closed it on any device. Brand-new installs skip it: the first-On
 * explainer already describes the manager, and "what changed" means nothing yet.
 * After its first update a new install counts as returning, but still skips a card
 * whose changes it was set up with (newSinceSetup).
 * The card is always available from the "What's changed" link.
 */
export function shouldShowWhatsChanged({
  id = whatsChangedId,
  server,
  localSeen,
  earlierUseHere,
}: {
  id?: string;
  /** null while loading or when the Mac could not be reached. */
  server: WhatsChangedStatus | null;
  localSeen: string[];
  /** This browser has keys an earlier version left behind. */
  earlierUseHere: boolean;
}): boolean {
  if (localSeen.includes(id)) return false;
  if (server?.available) {
    if (server.seen.includes(id)) return false;
    return server.returning === true && newSinceSetup(id, server.setupVersion);
  }
  return earlierUseHere;
}
