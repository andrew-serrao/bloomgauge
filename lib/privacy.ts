// More → Settings → Privacy (beta 56; Andrew, Tue Oct 6 19:4x–20:2x): every data switch in one
// place, one line each, in this order. The website's privacy notice (BK SEO) quotes these
// words, so change them here and tell BK SEO. Old homes (About, Help & feedback) keep only a
// one-line link here (PRIVACY_TARGET). Plain data, no imports, so the website can copy it; the
// two counts titles match featureCountsCopy and setupCountsCopy (lib/privacy.test.mjs).

/** Where every "moved to Privacy" link goes: the section on More › Settings. */
export const PRIVACY_TARGET = 'settings#privacy';
/** The words those links use for it. */
export const PRIVACY_PLACE = 'More → Settings → Privacy';
export const PRIVACY_NOTICE_URL = 'https://bloomgauge.io/privacy';
export const PRIVACY_NOTICE_LABEL = 'Privacy notice';

export const privacyTitle = 'Privacy';

/** The lead line (Andrew, 20:1x). */
export const privacyLead =
  'Apart from detailed usage data, beta usage reporting and phone offline notices, everything here is anonymous. All of it is optional, and BloomGauge works the same with it off.';
/** A build without offline notices (the public tree) never names them, as the Guide never
 * names a screen the build doesn't have. */
export const privacyLeadWithoutOffline =
  'Apart from detailed usage data and beta usage reporting, everything here is anonymous. All of it is optional, and BloomGauge works the same with it off.';
export const privacyLeadFor = (offlineNotices: boolean) =>
  offlineNotices ? privacyLead : privacyLeadWithoutOffline;

export type PrivacyRowId =
  | 'usage-data'
  | 'detailed-usage'
  | 'setup-counts'
  | 'auto-reports'
  | 'beta-usage'
  | 'offline-notices';
export type PrivacyRow = { id: PrivacyRowId; title: string; line: string };

/** The rows, top to bottom. Share anonymous usage data keeps its Learn more link and the
 * developer's note as its line (Andrew, Oct 2–3: never list what is counted). */
export const privacyRows: readonly PrivacyRow[] = [
  {
    id: 'usage-data',
    title: 'Share anonymous usage data',
    line: 'Learn more',
  },
  {
    // Pseudonymous, never "anonymous" (Andrew, Oct 27); lib/activity-sharing.ts activityCopy.
    id: 'detailed-usage',
    title: 'Share detailed usage data',
    line: 'A log of what BloomGauge does on this Mac, an hourly summary of its work and pay, and how its Switch and Stay calls turned out, with its chip and memory. Turning it on also sends the last 7 days of hourly summaries. Pseudonymous: a random ID, never your name or Darkbloom account.',
  },
  {
    id: 'setup-counts',
    title: 'Send anonymous setup counts',
    line: 'A few one-time counts that show where setup gets stuck. New installs only.',
  },
  {
    id: 'auto-reports',
    title: 'Send problem reports automatically',
    line: 'Sends the short report without asking each time. Never earnings, account or logs.',
  },
  {
    id: 'beta-usage',
    title: 'Share beta usage reports',
    // Sent every 6 h (native/usage_reporting.py REPORT_INTERVAL), so not "daily".
    line: 'A summary a few times a day with a random ID: app version, Mac type, memory range and which parts of the app you used. Off unless you turn it on.',
  },
  {
    id: 'offline-notices',
    title: 'Offline notices',
    line: 'A check-in with a random ID so we can tell you when this Mac goes offline.',
  },
];

export const privacyRow = (id: PrivacyRowId): PrivacyRow =>
  privacyRows.find((row) => row.id === id)!;

/** Offline notices are set up in Notifications (consent, the wait, the phone), a fold of the
 * same screen since pass 2: the row says whether they're on and opens them there. */
export const OFFLINE_NOTICES_TARGET = 'settings#offline-notices';
export const offlineNoticesOpen = 'Open in Notifications';

/** The one line an old home keeps. */
export const privacyMovedLine = 'Privacy switches are in';
