// One place for the "≈" before an estimate. No imports: anything can use it.

/** "≈" before an estimate, except one that already says it is under a floor ("<0.1¢/h"):
 * "≈<0.1¢/h" read as two hedges (QA, Oct 30). */
export const approx = (text: string) => (text.startsWith('<') ? text : `≈${text}`);
