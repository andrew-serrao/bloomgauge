// Shared by the in-app Guide and bloomgauge.io/guide. Plain data (and one pure filter,
// guideFor), so the website can copy this file unchanged. Keep labels matching the app's UI
// text. Beta 56 (Andrew, Oct 6): the Guide is about 800 words in closed sections (BK
// Onboarding's HELP-GUIDE-PRIVACY-B56.md), each label checked against the app.

export type GuideStep = {
  title?: string;
  text: string;
  /** Only in builds with the "Why not earning?" screen and the Reliability card (Guardian,
   * private for now). The website shows every step. */
  needsWhy?: boolean;
};
export type GuideSection = {
  id: string;
  title: string;
  summary: string;
  steps: GuideStep[];
  note?: string;
  /** A link for details, after the note (opens in the browser). */
  link?: { label: string; href: string };
  /** Only in builds with the "Why not earning?" screen (Guardian, private for now). */
  needsWhy?: boolean;
};
export type GuideProblem = {
  id: string;
  symptom: string;
  cause: string;
  fixes: string[];
};

export const guideSections: GuideSection[] = [
  {
    id: 'start',
    title: 'Get started',
    summary: 'BloomGauge sets up Darkbloom for you and keeps an eye on it.',
    steps: [
      {
        text: 'On a new Mac, press Agree and set up. BloomGauge installs Darkbloom, signs it in, downloads a model that fits this Mac and starts it. No Terminal needed. If Darkbloom is already on this Mac, press Open dashboard: nothing in Darkbloom changes.',
      },
      {
        text: 'Darkbloom then checks the Mac before it sends paid work. That usually takes a few minutes, sometimes a few hours.',
      },
      {
        text: 'Keep BloomGauge in Applications, keep the Mac awake and plugged in, and leave Open at Login on in the BloomGauge menu.',
      },
      {
        text: 'A new Mac starts on Simple view; More → Settings → View adds the pages marked Full view.',
      },
    ],
    note: 'Every data switch is in More → Settings → Privacy.',
  },
  // Pass 2 (redesign spec §4 Help): one section per tab, in the tab bar's order (Earnings,
  // Control, Analysis, More); the ids stay, so the website's links keep working.
  {
    id: 'earnings',
    title: 'Earnings',
    summary: 'Overview starts with what this Mac earns now.',
    steps: [
      {
        title: 'Now ¢/h',
        // One definition of the pay zones for the Now card and Analysis (lib/pay-zones.ts
        // cardYardstick's levels).
        text: 'What this Mac earns per hour over the last 30 minutes, on the Fair, Good and Great you set under Model demand’s zones. On fire is above your Mac’s best hours; below Fair is Quiet. Until you set them, there are no words. Under it: “2.3× normal for 5 PM”.',
      },
      {
        title: 'Totals',
        text: 'Today, Last 7 days, Balance (what’s in your Darkbloom account) and Earned in total.',
      },
      {
        title: 'What pays now',
        text: 'Which model pays best on this Mac now, and what yours pays.',
      },
      {
        text: 'Confirmed amounts come from your Darkbloom account. Estimates are marked “≈” and never count as earned. Earnings detail shows earnings over time; Days lists each day and Credits every credit.',
      },
      {
        text: 'Reliability, last on Overview in Full view, shows how much of the time Darkbloom paid this Mac and what got in the way.',
        needsWhy: true,
      },
      {
        text: 'To see several Macs together (Full view), add each in All Macs › Connect a Mac with its Phone access address. A Mac without Darkbloom can just watch: choose Watch my other Macs during setup. Add another Mac sends the download link.',
      },
    ],
  },
  {
    id: 'models',
    title: 'Control',
    summary:
      'Control → Now shows what’s running and lets you change it. Pick a mode:',
    steps: [
      {
        title: 'Manual',
        text: 'You pick the models: tick as many as you like, then Confirm. BloomGauge warns when they won’t all fit in memory.',
      },
      {
        title: 'Manager',
        text: 'BloomGauge runs the model expected to pay most here and recovers by itself. It switches only when another clearly pays more for 15 minutes. Once a day at most, it may try an unproven model for an hour (Control → Now → Settings).',
      },
      {
        title: 'Autopilot',
        text: 'Darkbloom manages which of this Mac’s models are loaded. Join or leave it here.',
      },
      {
        text: 'Tap a mode to see its options, then Confirm; nothing changes before that. Manager: Run is Recommended, or a model you choose that it keeps. Manual: tick models, then Run for and Then. End trial or End trip ends it early.',
      },
      {
        text: 'Manager Switching Rules (Full view): Off (the default) or Custom rules. Off: the Manager runs Recommended alone.',
      },
      {
        text: 'To add your own rules, open Control → Manager Switching Rules, set a model to Allowed and choose Switch at and Back below: the Load where it switches and comes back. A trip comes back to the Manager’s model. Manager history lists every move and why.',
      },
      {
        text: 'After 12+ minutes on one request, the status says Working on a long request (Looks stuck if it hung), and Restart Darkbloom offers Restart now (unpaid).',
      },
    ],
  },
  {
    id: 'demand',
    title: 'Analysis',
    summary:
      'Analysis shows each model’s Load: requests per Mac serving it right now.',
    steps: [
      {
        text: 'Models shows which model pays best now and at each Load. Network shows demand over the day and week. Activity (Full view) shows what reached this Mac. Load is often shown against usual for this hour (“2.1× usual”). High load isn’t always better pay: more Macs join, and the load per Mac drops.',
      },
    ],
  },
  {
    id: 'phone',
    title: 'More',
    summary: 'Settings, This Mac and Help, and your phone.',
    steps: [
      {
        text: 'To check in from your phone, press Set up on your phone on Overview. Private link: view only, nothing to install. Tailscale: the full app with controls; install it on the Mac and phone with one account, then choose Enable phone access in More → Settings and scan the QR code.',
      },
      {
        text: 'More → Settings → Notifications chooses which alerts reach the Mac and your phone, with Demand watch and offline notices.',
      },
    ],
  },
  {
    id: 'states',
    title: 'States you’ll see',
    summary: 'Each Mac shows one status; hover or tap for why.',
    steps: [
      {
        text: "Working on a request · Serving · Waiting for paid jobs · Loading · Switching · Stopped (by you, by BloomGauge or for an update) · Offline · Can't reach (All Macs can’t reach that Mac) · Not earning, with a short reason.",
      },
      {
        text: 'For the story behind Not earning, open More → Why not earning? It names the first thing Darkbloom checks before it pays that isn’t OK, and whether it’s on your Mac or Darkbloom’s side.',
        needsWhy: true,
      },
    ],
  },
  {
    id: 'app-updates',
    title: 'Updates',
    summary:
      'BloomGauge updates itself when you’re away or not using it, never during a model switch.',
    steps: [
      {
        text: 'Check for updates and Update BloomGauge automatically are in More → Help. When an update brings something new, What’s new on Overview says what. Darkbloom updates itself separately.',
      },
      {
        text: 'Reliability (Overview, Full view) shows how long its updates took.',
        needsWhy: true,
      },
    ],
  },
  {
    id: 'reports',
    title: 'Something wrong?',
    summary: 'Try Troubleshooting in More → Help first.',
    steps: [
      {
        text: 'Then use Report a problem. It sends the app version, Mac chip and memory size, and connection and Manager status codes, never earnings, account details, model names or logs. Add a note if you like, or Ask in Slack.',
      },
      {
        text: 'Export my data (More → Help) saves daily earnings by model as a CSV.',
      },
      {
        text: 'To send reports without being asked, turn on Send problem reports automatically in More → Settings → Privacy.',
      },
    ],
  },
];

/** The "Something else" fix that points to the "Why not earning?" screen: only in builds with
 * it (guideFor). */
export const whyNotEarningFix =
  'Open More → Why not earning? It names the first thing Darkbloom checks that isn’t OK.';

export const guideProblems: GuideProblem[] = [
  {
    id: 'setup',
    symptom: 'Darkbloom needs setup, or Provider offline on a new Mac',
    cause:
      'Darkbloom isn’t installed, signed in or started on this Mac yet, so there is nothing to earn with.',
    fixes: [
      'Open Overview and press Agree and set up. BloomGauge installs Darkbloom, signs it in, downloads a model that fits this Mac and starts it. Each step ticks by itself.',
      'If BloomGauge can’t set it up (for example a developer build of Darkbloom), install Darkbloom from darkbloom.dev, then reopen BloomGauge.',
      'Darkbloom then approves the Mac before it sends paid work: usually a few minutes, sometimes a few hours. The card goes away once the Mac is serving.',
    ],
  },
  {
    id: 'login',
    symptom: 'No Darkbloom login found, or Login expired',
    cause:
      'BloomGauge reads earnings with the login Darkbloom saves on this Mac, and it is missing or expired.',
    fixes: [
      'On the Mac, press Sign in to Darkbloom in the Earnings notice on Overview. Your browser opens: sign in, check that it shows the code BloomGauge shows, and approve this Mac. No Terminal needed.',
      'BloomGauge then restarts Darkbloom so it uses the new login (or starts it, unless you stopped it), and notices the sign-in by itself, usually within seconds and always within a minute.',
      'On the phone, the notice says to do this on the Mac.',
    ],
  },
  {
    id: 'sleep',
    symptom: 'Earning stopped after unplugging, closing the lid or a restart',
    cause:
      'A sleeping Mac can’t earn. On battery, the Mac runs only until the battery is nearly empty, then sleeps. Closing the lid puts it to sleep, even when plugged in, unless an external display is connected. After a restart, it waits for your login when FileVault is on or automatic login is off.',
    fixes: [
      'Keep the Mac plugged in while it serves, with the lid open or an external display connected.',
      'After a restart, such as a macOS update, log in so Darkbloom can start again.',
      'Power alerts (More → Settings → Notifications) tell you when this Mac has earned on battery for 2 minutes, and at 30% and 15%.',
    ],
  },
  {
    id: 'roster',
    symptom:
      'Getting ready: waiting for a fresh match between this Mac and Darkbloom’s provider list',
    cause:
      'Before switching models, BloomGauge confirms this Mac appears in Darkbloom’s public provider list. Right after a restart, or while Darkbloom reconnects, the Mac can be missing for a few minutes.',
    fixes: [
      'Make sure Darkbloom is running and online: Overview shows Serving or Waiting for paid jobs, not Stopped.',
      'Wait a few minutes, then choose Try turning on again.',
      'If it keeps timing out, choose Manual, restart the current model, wait until it shows Serving, then choose Manager again.',
    ],
  },
  {
    id: 'battery',
    symptom: 'Model switching waits while the Mac is on battery power',
    cause:
      'On battery, BloomGauge holds off optional moves (trips, trials and automatic tests), because loading a model is heavy work. Restores, your own picks and switching a running model still happen.',
    fixes: ['Plug in the Mac. Waiting moves continue on their own.'],
  },
  {
    id: 'memory',
    symptom: 'A large model won’t load, or needs more memory',
    cause:
      'macOS keeps the last model’s files in its file cache, and Darkbloom counts that memory as in use.',
    fixes: [
      'Give BloomGauge permission to clear the file cache: open Model & service details on Control → Now, choose Enable cache cleanup and approve with your Mac password. It allows only the purge command, with no options.',
      'With permission, BloomGauge clears the cache before every switch, and the Manager counts that memory when it checks whether a larger model fits.',
      'Close memory-heavy apps if it still says more memory is needed.',
    ],
  },
  {
    id: 'hot',
    symptom: 'Switching waits because the Mac is hot',
    cause:
      'BloomGauge pauses switches while temperatures are high to avoid throttling.',
    fixes: [
      'Leave it be; it resumes when the Mac cools. Make sure vents are not blocked.',
    ],
  },
  {
    id: 'stale',
    symptom: 'Numbers say stale or reconnecting after sleep',
    cause:
      'Nothing is collected while the Mac sleeps. BloomGauge labels older readings instead of showing them as new.',
    fixes: [
      'Wait a minute after waking for fresh readings.',
      'To avoid gaps, keep the Mac awake while it serves.',
    ],
  },
  {
    id: 'phone',
    symptom: 'The phone page won’t load',
    cause:
      'The phone reaches your Mac through its private link or Tailscale, and only while the Mac is awake.',
    fixes: [
      'With Tailscale, check it is connected on both devices with the same account.',
      'Open More → Settings on the Mac and confirm the private link or phone access is on.',
      'Keep the Mac awake and online.',
    ],
  },
  {
    id: 'automatic',
    symptom: 'Is it fully automatic?',
    cause:
      'The Manager keeps your model loaded and restarts Darkbloom if it stalls.',
    fixes: [
      'Yes. It runs the recommended model and now and then tries a new one for an hour; Custom rules in Control → Manager Switching Rules add switches on load.',
    ],
  },
  {
    id: 'other',
    symptom: 'Something else',
    cause: 'Anything not listed here.',
    fixes: [
      whyNotEarningFix,
      'Send a report from More → Help, or email support@bloomgauge.io.',
    ],
  },
];

/** The Guide for this build. `why`: it has the "Why not earning?" screen and the Reliability
 * card (Guardian, private for now). Without them, the sections and steps about them and the fix
 * that points to the screen are left out, so a public-tree build never names a screen it
 * doesn't have. The website, which describes the released app, uses the whole Guide
 * (guideSections, guideProblems). */
export function guideFor(why: boolean): {
  sections: GuideSection[];
  problems: GuideProblem[];
} {
  if (why) return { sections: guideSections, problems: guideProblems };
  return {
    sections: guideSections
      .filter((section) => !section.needsWhy)
      .map((section) => ({
        ...section,
        steps: section.steps.filter((step) => !step.needsWhy),
      })),
    problems: guideProblems.map((problem) => ({
      ...problem,
      fixes: problem.fixes.filter((fix) => fix !== whyNotEarningFix),
    })),
  };
}
