// Anonymous feature counts: the fixed list of everything BloomGauge may count
// (work/feature-counts-2026-10-02/SPEC.md; Andrew, Oct 2 2026). native/feature_counts.py keeps
// the same list (test_feature_counts.py compares them) and so does the storefront's
// /api/features/v1, which ignores names it doesn't know yet. A new name goes here, in
// feature_counts.EVENTS, and to the storefront helper. Each name is at most 64 characters:
// lowercase letters, digits and underscores in two to four dot-separated parts.

/** A screen became visible, once per visit (lib/feature-counts.ts countScreen), keyed by the
 * app's own screen ids (components/dashboard/app-navigation.tsx). */
export const featureScreens = {
  overview: 'screen.earnings.overview',
  charts: 'screen.earnings.charts',
  // No screen any more (the card is last on Overview, Andrew Oct 6); the name stays until
  // native/feature_counts.py drops it too, so the two lists keep matching.
  reliability: 'screen.earnings.reliability',
  /** Beta 56: the old Models overview and Model controls on one page. */
  now: 'screen.models.now',
  // Merged into Network (1.63, Andrew Oct 19); the name stays until native/feature_counts.py
  // drops it too.
  demand: 'screen.optimizer.demand',
  history: 'screen.optimizer.history',
  /** Beta 56: Switch rules + Manage. */
  rule: 'screen.models.rule',
  machines: 'screen.macs',
  tools: 'screen.more',
  /** Beta 56: Darkbloom + Hardware + Energy. */
  'this-mac': 'screen.more.this_mac',
  /** Beta 56: Throughput + Sessions + Workload. */
  activity: 'screen.more.activity',
  /** Beta 56: Network traffic + Reputation. */
  network: 'screen.more.network',
  why: 'screen.more.why_not_earning',
  /** Beta 56: Guide + Help & feedback (its name, kept) + About. */
  help: 'screen.more.help',
  /** Beta 56: Phone access + appearance, layout and the counts switches. */
  settings: 'screen.more.settings',
  // More › Advanced (ids and names unchanged).
  diagnostics: 'screen.optimizer.diagnostics',
  processes: 'screen.more.processes',
  sources: 'screen.more.sources',
  // No screen since 1.63 (a closed row on Analysis › Network); the name stays until
  // native/feature_counts.py drops it too.
  fleet: 'screen.more.network_fleet',
} as const;

/** Parts of a screen that open on request, counted when opened (beta 56). */
export const featureSections = {
  /** The More hub's closed Advanced row. */
  advanced: 'screen.more.advanced',
} as const;

/** Key buttons, counted when pressed (or, where a reply matters, when the Mac accepted it). */
export const featureActions = [
  /** Any confirmed model change: Switch, Start, Try, Pin, Turn off Autopilot and switch. */
  'action.model_switch',
  /** "Try X for 2 h" (a trial under the Manager). */
  'action.model_trial',
  /** Manager on (or Optimizer on in the older mode), including "Let BloomGauge choose". */
  'action.manager_on',
  /** Off (Manual in the older mode). */
  'action.manager_off',
  /** "Join Darkbloom Autopilot", confirmed and accepted. */
  'action.autopilot_on',
  /** "Turn off Autopilot", confirmed and accepted. */
  'action.autopilot_off',
  'action.keep_earning_on',
  'action.keep_earning_off',
  'action.keep_loaded_on',
  'action.keep_loaded_off',
  /** More → Help → App updates → Check for updates. */
  'action.update_check',
  /** A problem report the person sent (the full report or the one-tap card; not automatic). */
  'action.report_problem_sent',
  /** Earnings → Overview → Edit layout → Done. */
  'action.layout_saved',
  /** A saved layout shows a card that was hidden. */
  'action.widget_added',
  /** …and that card is Power draw, GPU use or Power over time. */
  'action.power_widget_added',
  /** The Add another Mac sheet opened (Overview card, More, My Macs). */
  'action.add_mac_opened',
  /** Control → Now → Nudge key → Test my Mac, accepted. */
  'action.test_my_mac',
  /** Nudge key saved in the Keychain. */
  'action.nudge_key_saved',
  'action.temperature_unit_changed',
  /** More → Settings → Phone access → Enable phone access. */
  'action.phone_pairing_started',
  /** Control → Now → What’s changed. */
  'action.whats_changed_opened',
  /** Control → Manager Switching Rules → Save rules, accepted. */
  'action.switch_rules_saved',
  /** …and the save changed who decides (Manager + my rules / Only my rules). */
  'action.switch_rules_mode',
] as const;

/**
 * Tasks: start, done, and how many clicks it took (the start counts as the first; every click
 * on a button, link or control until done adds one). Not done within 10 minutes: start only.
 */
export const featureTasks = [
  /** The model list opens (any way) → a model change is confirmed. */
  'switch_model',
  /** More → Why not earning? opens → its explanation has been on screen for 5 seconds. */
  'why_not_earning',
  /** The Add another Mac sheet opens → the QR code shows, or the link is copied or shared. */
  'add_mac',
  /** The problem report opens → it is sent. */
  'report_problem',
  /** "Switch model…" with the Manager on → Try or Pin confirmed. */
  'change_home_model',
  /** "Manual (pin)" → the pick is confirmed as your pick. */
  'pin_model',
] as const;

export const stepBuckets = ['1', '2', '3_4', '5_plus'] as const;

export type FeatureScreen = keyof typeof featureScreens;
export type FeatureTask = (typeof featureTasks)[number];
export type StepBucket = (typeof stepBuckets)[number];
export type FeatureEvent =
  | (typeof featureScreens)[FeatureScreen]
  | (typeof featureSections)[keyof typeof featureSections]
  | (typeof featureActions)[number]
  | `task.${FeatureTask}.${'start' | 'done' | `steps_${StepBucket}`}`;

/** Clicks from start to done, in the four buckets the report keeps. */
export function stepBucket(steps: number): StepBucket {
  return steps <= 1 ? '1' : steps === 2 ? '2' : steps <= 4 ? '3_4' : '5_plus';
}

/** Every name, in a fixed order: screens, actions, then each task's six. */
export const featureEvents: readonly FeatureEvent[] = [
  ...Object.values(featureScreens),
  ...Object.values(featureSections),
  ...featureActions,
  ...featureTasks.flatMap((task) => [
    `task.${task}.start` as const,
    `task.${task}.done` as const,
    ...stepBuckets.map((b) => `task.${task}.steps_${b}` as const),
  ]),
];

const known = new Set<string>(featureEvents);

export function isFeatureEvent(value: unknown): value is FeatureEvent {
  return typeof value === 'string' && known.has(value);
}
