// The longest the website keeps any anonymous usage data, in days: the one place the app states
// it, in the developer's note under the quiet ask and under the switch in More → Settings → Privacy.
// Andrew, Oct 3: 180. Pay summaries go at 45 and feature counts at 180, hence "within".
export const USAGE_RETENTION_DAYS = 180;

/** The developer's personal note (Andrew, Oct 3): a quiet line under the quiet ask and the
 * switch, never on the setup screen. */
/** Under the switch in More → Settings → Privacy (Andrew, Oct 30 pass): the facts only; the full
 * note stays on the quiet ask. */
export const developerNoteShort = `Anonymous, and deleted within ${USAGE_RETENTION_DAYS} days.`;

export const developerNote = `From the developer: this data is anonymous and deleted within ${USAGE_RETENTION_DAYS} days. It helps new Darkbloom and BloomGauge users get better numbers and make better model choices sooner, and improves BloomGauge for everyone already using it. Better data, better results for all.`;
