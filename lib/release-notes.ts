export type ReleaseNotes = {
  installedVersion: string;
  /** This Mac finished setup on the installed version (collector ≥ onboarding). */
  newInstall?: boolean;
  /** Beta builds: the beta number from the bundled notes' id ("bloom-1.36.64-beta45"). */
  beta?: number;
  release: {
    id: string;
    version: string;
    title: string;
    highlights: { title: string; detail: string }[];
  } | null;
};
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const text = (v: unknown, limit: number): v is string =>
  typeof v === 'string' && v.trim().length > 0 && v.length <= limit;
export function validReleaseNotes(v: unknown): v is ReleaseNotes {
  if (!record(v) || !text(v.installedVersion, 64)) return false;
  if (v.newInstall !== undefined && typeof v.newInstall !== 'boolean')
    return false;
  if (
    v.beta !== undefined &&
    !(Number.isInteger(v.beta) && Number(v.beta) >= 1 && Number(v.beta) <= 9999)
  )
    return false;
  const r = v.release;
  return (
    r === null ||
    (record(r) &&
      text(r.id, 100) &&
      text(r.version, 64) &&
      r.version === v.installedVersion &&
      text(r.title, 160) &&
      Array.isArray(r.highlights) &&
      r.highlights.length > 0 &&
      r.highlights.length <= 12 &&
      r.highlights.every(
        (h) => record(h) && text(h.title, 120) && text(h.detail, 800),
      ))
  );
}
/** A real app version ("1.36.65"); null when run from source ("development", "unknown"). */
export function shownVersion(version: unknown): string | null {
  return typeof version === 'string' &&
    /^\d{1,3}\.\d{1,3}\.\d{1,4}$/.test(version)
    ? version
    : null;
}

/**
 * How people know the running build. Andrew (Oct 1): beta testers think in betas, so a beta
 * build is "Beta 45" as well as 1.36.64; personal and source builds are the version alone.
 */
export function buildName(notes: ReleaseNotes | null | undefined): {
  version: string | null;
  beta: number | null;
} {
  const version = shownVersion(notes?.installedVersion);
  return { version, beta: version && notes?.beta ? notes.beta : null };
}

/** A release's short name (Andrew, Oct 9: one version convention from 58, "BloomGauge 1.58"):
 * major.minor for a .0 release ("1.58"), the full version otherwise ("1.58.1", "1.36.76"). */
export function shortVersion(version: string): string {
  return version.endsWith('.0') ? version.slice(0, -2) : version;
}

/** The app and its build, as the Mac window's title says it: "BloomGauge 1.58". No beta
 * number since 58 (Andrew, Oct 9). */
export function appTitle(
  notes: ReleaseNotes | null | undefined,
  fallbackVersion?: string | null,
): string {
  const { version } = buildName(notes);
  const shown = version ?? shownVersion(fallbackVersion);
  return shown ? `BloomGauge ${shortVersion(shown)}` : 'BloomGauge';
}

/**
 * The What's new card's words. A tester (Slack, Oct 1) couldn't tell that its version is
 * the one running, or what "Review changes" opened: the card names the build ("Beta 45
 * (1.36.64)"), says it is the one on this Mac, and the button says it shows that build's
 * changes (in the card, below).
 */
export function releaseNoticeCopy(notes: ReleaseNotes | null): {
  heading: string;
  summary: string | null;
  button: string;
} {
  const { version } = buildName(notes);
  const shown = version ? shortVersion(version) : null;
  return {
    heading: shown ? `What’s new in BloomGauge ${shown}` : 'What’s new in BloomGauge',
    summary: notes?.release ? `Now on this Mac: ${notes.release.title}` : null,
    button: shown ? `See what changed in ${shown}` : 'See what changed',
  };
}
export const releaseSeenKey = 'bloom-release-notes-seen-v1';
export const releaseNoticesKey = 'bloom-release-notices-enabled-v1';
export function readSeenReleases(raw: string | null): string[] {
  try {
    const value: unknown = JSON.parse(raw || '[]');
    return Array.isArray(value)
      ? value.filter((v): v is string => text(v, 100)).slice(-16)
      : [];
  } catch {
    return [];
  }
}
export function markReleaseSeen(raw: string | null, id: string): string {
  return JSON.stringify(
    [...new Set([...readSeenReleases(raw), id])].slice(-16),
  );
}

/**
 * The Overview "What's new" banner, after an update only:
 * - 'hide': not now (a brand-new install, its own version: nothing is "new" yet);
 * - 'yield': the "What's changed" card is due, so the banner steps aside for good
 *   for this release (mark it seen): one notice per update, never both at once;
 * - 'show': the banner.
 * Either way it stays available from More → Help → What's new.
 */
export function releaseBanner({
  notes,
  seen,
  enabled,
  whatsChangedDue,
}: {
  notes: ReleaseNotes | null;
  seen: string[];
  enabled: boolean;
  whatsChangedDue: boolean;
}): 'show' | 'hide' | 'yield' {
  const release = notes?.release;
  if (!release || seen.includes(release.id) || notes?.newInstall === true)
    return 'hide';
  if (whatsChangedDue) return 'yield';
  return enabled ? 'show' : 'hide';
}
