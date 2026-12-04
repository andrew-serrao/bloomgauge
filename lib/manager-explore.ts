/** Settings → "Let the Manager try new models" (native/explore.py): now and then, at most once a
 * day, the Manager runs for an hour a model no Mac like this one has real pay for, then keeps it
 * only if its own hour of pay keeps it the recommended model. On by default. */
export const EXPLORE_KIND = 'explore';
/** A send that timed out or was cut off (the same words as Guardian's switches use; kept here
 * because the public build has no Guardian modules). */
export const INTERRUPTED = 'Interrupted · checking…';

export type ExploreTrial = {
  model: string;
  from: string | null;
  startedAt: number;
  judgeAt: number;
  firstJobBy: number;
  predictedUsdPerHour: number | null;
  fromUsdPerHour: number | null;
};
export type ExploreView = { on: boolean; nextAt: number | null; trial: ExploreTrial | null };
export type ExploreRequest = { action: 'manager-explore'; on: boolean };

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** The control poll's manager.explore, or null when this Mac's BloomGauge has none. */
export function readExplore(value: unknown): ExploreView | null {
  const manager =
    value && typeof value === 'object' && 'manager' in value
      ? (value as { manager: unknown }).manager
      : null;
  const e =
    manager && typeof manager === 'object' && 'explore' in manager
      ? (manager as { explore: unknown }).explore
      : null;
  if (!e || typeof e !== 'object') return null;
  const v = e as Record<string, unknown>;
  if (typeof v.on !== 'boolean') return null;
  const t = v.trial && typeof v.trial === 'object' ? (v.trial as Record<string, unknown>) : null;
  const trial =
    t && typeof t.model === 'string' && num(t.startedAt) !== null
      ? {
          model: t.model,
          from: typeof t.from === 'string' ? t.from : null,
          startedAt: num(t.startedAt)!,
          judgeAt: num(t.judgeAt) ?? num(t.startedAt)! + 65 * 60,
          firstJobBy: num(t.firstJobBy) ?? num(t.startedAt)! + 20 * 60,
          predictedUsdPerHour: num(t.predictedUsdPerHour),
          fromUsdPerHour: num(t.fromUsdPerHour),
        }
      : null;
  return { on: v.on, nextAt: num(v.nextAt), trial };
}

export function exploreRequest(on: boolean): ExploreRequest {
  return { action: 'manager-explore', on };
}

export const EXPLORE_LINE = 'At most once a day, an hour on a model with no real pay yet';

export function exploreExplain(): string {
  return (
    'The Manager only switches on real pay, so a model nobody with a Mac like yours has run ' +
    'never gets tried. With this on, at most once a day, it runs such a model for an hour when ' +
    'its estimate is at least 20% above what you run now. No job in the first 20 minutes: it ' +
    'goes straight back. After the hour it keeps the model only if your own pay keeps it the ' +
    'recommended one. A trial never starts a hold on either model.'
  );
}

/** The trip row's lines while a trial runs. */
export function exploreTrialLine(t: ExploreTrial, at: (s: number) => string): string {
  return `Back sooner if no job by ${at(t.firstJobBy)} · judged at ${at(t.judgeAt)} on your own pay`;
}
