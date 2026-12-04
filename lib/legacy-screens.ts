/**
 * Screen ids from earlier builds and where they live now (TRIM-UI "LOCKED NAV MAP", beta 56).
 * Every entry point reads it (`?screen=`, the saved `bloom-screen`, in-app `navigate()`,
 * `selectTab`, Why not earning?'s fix buttons, notifications), so old links, saved sessions,
 * Guide links, peers and notifications queued before an update still land somewhere.
 * A target is a screen id, or `screen#section` when the old screen became a section of a
 * bigger one (the page scrolls to that card, and opens it when it is a toggle).
 * Unknown ids still fall back to Overview, as before.
 */
export const legacyScreens: Readonly<Record<string, string>> = {
  // Earnings
  /** Beta 55: the Target report went. Its slot was a Reliability tab for a day; that card
   * now sits on Overview (Andrew, Oct 6; under Your Macs on a Mac since 1.62), so both ids
   * open Overview at that card (TRIM-UI `overview#reliability`; the card's element id is
   * `overview-reliability`). */
  target: 'overview#overview-reliability',
  reliability: 'overview#overview-reliability',
  /** Credits is the Credits view inside Earnings detail. */
  credits: 'charts#credits',
  // Models (the tab was Optimizer)
  /** The old Models overview and Model controls are one page: Now. */
  test: 'now',
  switch: 'now#controls',
  results: 'history',
  rules: 'rule',
  /** Manage (the old Models hub): its links are the Go to card on Now (1.62 polish). */
  'optimizer-tools': 'now#manage',
  /** Pair tests went (beta 58); pairs this Mac served stay in Model history. */
  pairs: 'history',
  // More
  darkbloom: 'this-mac#darkbloom',
  hardware: 'this-mac#hardware',
  energy: 'this-mac#energy',
  throughput: 'activity#throughput',
  sessions: 'activity#sessions',
  workload: 'activity#workload',
  traffic: 'network#traffic',
  /** 1.63: reputation shows once, on Analysis › Activity. */
  reputation: 'activity#reputation',
  /** 1.63: the fleet is a closed row on Analysis › Network. */
  fleet: 'network#fleet',
  /** 1.63: Demand and Network became one tab, Analysis › Network (Andrew, Oct 19). */
  demand: 'network',
  access: 'settings#phone',
  guide: 'help#guide',
  support: 'help#feedback',
  plan: 'help#about',
  /** Community went; its Slack link is in Help & feedback. */
  community: 'help#feedback',
};

/** Cards that moved to another screen (redesign pass 2, 1.62): `screen#section` → the target
 * that shows it now. The home's Model comparisons, saved sessions and Guide links that name the
 * old place open the new one. */
export const movedSections: Readonly<Record<string, string>> = {
  /** Decision details sit next to the Manager's history on More › Diagnostics. */
  'network#decision-details': 'diagnostics#decision-details',
  /** When it pays you is this Mac's pay by hour: Analysis › Models. */
  'network#when-it-pays': 'history#when-it-pays',
  /** Notifications are app-wide: a fold of More › Settings, no longer on Control › Now. */
  'now#notifications': 'settings#notifications',
};

/** `selectTab` keys from earlier builds (the tab bar's ids before beta 56) → the screen
 * they open now. `network` keeps its old meaning: model demand, on Analysis › Network since
 * 1.63. */
export const legacyTabs: Readonly<Record<string, string>> = {
  mac: 'overview',
  optimizer: 'now',
  network: 'network',
  community: 'help',
  workload: 'activity',
  more: 'tools',
};

/** A target split into its screen id and the section (card) to scroll to, if any. */
export function splitScreenTarget(target: string): {
  screen: string;
  section: string | null;
} {
  const hash = target.indexOf('#');
  if (hash < 0) return { screen: target, section: null };
  return {
    screen: target.slice(0, hash),
    section: target.slice(hash + 1) || null,
  };
}

/** The current target for a screen id (or `screen#section`) of any age. A section named
 * by the caller wins over the one the map adds. */
export function legacyScreen(id: string | null | undefined): string | null {
  if (id == null) return null;
  const { screen, section } = splitScreenTarget(id);
  let target = id;
  if (Object.hasOwn(legacyScreens, screen)) {
    const moved = splitScreenTarget(legacyScreens[screen]);
    const part = section ?? moved.section;
    target = part ? `${moved.screen}#${part}` : moved.screen;
  }
  // A card that moved screens opens where it is now.
  return Object.hasOwn(movedSections, target) ? movedSections[target] : target;
}

/** The screen a `selectTab` key of any age opens, or null for an unknown key. */
export function legacyTab(key: string): string | null {
  return Object.hasOwn(legacyTabs, key) ? legacyTabs[key] : null;
}
