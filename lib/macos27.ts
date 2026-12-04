// macOS 27 and base rewards (Darkbloom 0.9.18, #1344; BK Onboarding's spec
// work/onboarding-2026-09-30/MACOS27.md, Oct 7). Darkbloom now pays base rewards (the reward for a
// loaded model, every 5 minutes) only on macOS 27 or later with Apple's App Attest, and routes NEW
// providers only on macOS 27 or later. Request pay and balances are unchanged. Macs set up earlier
// below 27 keep serving, with no base reward. Production enforcement was not confirmed on Oct 7.
//
// Two switches (the app reads no site config, so they are constants; BK Main, Oct 7). Native
// mirror: native/macos27.py (the menu bar's line). This file imports nothing, so node's test
// runner loads it directly.

/** New-provider setup needs macOS 27 (flow B's requirement check and Overview's Darkbloom setup
 * card): on 26 or lower the check fails and Software Update is the main button. Off: the earlier
 * rule (26 works, 27 recommended). ON: Andrew, Oct 7 11:52, "we should definitely apply that
 * macos 27 check now right? dont want people not getting any work". BloomGauge's own installer
 * (native/darkbloom_setup.py MIN_MACOS) already needs 27 either way. */
export const NEW_SETUP_REQUIRES_27 = true;

/** The existing-provider notices: flow A's line, the status line ("Why not earning?", Overview's
 * line, the menu bar) and Overview's weekly card. They show only when BK Guardian's
 * verdict.outside says base rewards are actually missing because of macOS ('base-macos27').
 * Off until a Mac on 26 or lower is confirmed to have lost base rewards. */
export const BASE_REWARD_NOTICE_27 = false;

export const MACOS_FOR_BASE = 27;

// ---- Words (BK Onboarding, Oct 7) --------------------------------------------------------

/** Flow A, under the existing-user status line, with [Open Software Update]. */
export const existingSetupLine =
  'Darkbloom pays base rewards only on macOS 27 or later. Request pay continues.';
/** The status line's reason, after "Serving · " (the glossary's state line). */
export const statusReason = 'no base reward below macOS 27';
/** 'base-app-attest' (macOS 27, no App Attest): the shorter reason; Guardian's text says why. */
export const appAttestReason = 'no base reward';
/** The sentence under the status line when Guardian sends no words of its own. */
export const statusSentence =
  'Darkbloom now pays base rewards only on macOS 27 or later. Request pay continues. This is Darkbloom’s rule, not BloomGauge.';
/** 'base-app-attest' when Guardian sends no words: App Attest can fail from the Mac's own
 * settings, so never "Darkbloom's side" (nightly check, Oct 8). */
export const appAttestSentence =
  'Darkbloom isn’t paying this Mac base rewards right now: it hasn’t confirmed this Mac’s App Attest check. Request pay continues. Not BloomGauge.';
/** Overview's weekly card. */
export const card = {
  title: 'Update to macOS 27 to get base rewards again.',
  body: 'Darkbloom now pays base rewards only on macOS 27 or later. Request pay is unchanged.',
  later: 'Not now',
  /** On the phone: Software Update opens on the Mac only. */
  remote: 'Update from that Mac: System Settings → General → Software Update.',
} as const;
/** Your earning days: the end-of-day estimate adds no base reward on such a Mac. */
export const outlookBaseLine =
  'No base rewards ahead: Darkbloom pays them only on macOS 27 or later.';

// ---- Guardian's verdict.outside ----------------------------------------------------------

export type BaseOutsideCode = 'base-macos27' | 'base-app-attest';
export const BASE_OUTSIDE_CODES: readonly BaseOutsideCode[] = [
  'base-macos27',
  'base-app-attest',
];

export type BaseOutside = {
  code: BaseOutsideCode;
  /** Guardian's own sentence (no Terminal), or null. */
  words: string | null;
  since: number | null;
  /** The macOS version Guardian read ('26.5'), and its major (26). */
  version: string | null;
  major: number | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const shortText = (v: unknown, limit: number): string | null =>
  typeof v === 'string' && v.trim() && v.length <= limit ? v.trim() : null;

/** "26.5" -> 26, 26 -> 26; anything else -> null. */
export function majorOf(value: unknown): number | null {
  if (finite(value))
    return Number.isInteger(value) && value > 0 && value < 1000 ? value : null;
  const match = /^(\d{1,3})(?:\.\d{1,3}){0,2}$/.exec(
    typeof value === 'string' ? value.trim() : '',
  );
  return match ? Number(match[1]) : null;
}

/** GET /api/guardian/health's verdict.outside, when it is one of the base-reward codes. Read
 * defensively: BK Guardian's payload (branch guardian/b56-macos27) names the cause `code`; beta
 * 54's outside lines name it `reason`, so either is read. The version may come as `macOS`,
 * `version` or `osVersion` (a string) or `osMajor` / `major` (a number). Anything else: null. */
export function readBaseOutside(value: unknown): BaseOutside | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  // The first of `code`, `reason` that names a base-reward cause (native/macos27.py alike).
  const code = [v.code, v.reason].find(
    (c): c is BaseOutsideCode =>
      typeof c === 'string' &&
      (BASE_OUTSIDE_CODES as readonly string[]).includes(c),
  );
  if (!code) return null;
  const version =
    shortText(v.macOS, 20) ??
    shortText(v.version, 20) ??
    shortText(v.osVersion, 20);
  const major =
    majorOf(version) ?? majorOf(v.osMajor) ?? majorOf(v.major) ?? null;
  return {
    code,
    words: shortText(v.words, 600),
    since: finite(v.since) ? v.since : null,
    version: version && majorOf(version) != null ? version : null,
    major,
  };
}

/** verdict.outside from a whole /api/guardian/health reply (null when there is none). */
export function baseOutsideFromHealth(health: unknown): BaseOutside | null {
  if (!health || typeof health !== 'object') return null;
  const verdict = (health as Record<string, unknown>).verdict;
  if (!verdict || typeof verdict !== 'object') return null;
  return readBaseOutside((verdict as Record<string, unknown>).outside);
}

export type BaseNoticeKind = 'macos27' | 'app-attest';

/** Which notice to show, or null: the switch is on and Guardian says base rewards are missing
 * because of macOS ('macos27': the line, the status and the card) or App Attest ('app-attest':
 * the status with Guardian's own words; never the macOS card). A 'base-macos27' that a version
 * of 27 or later contradicts (Guardian's own, or this Mac's as the page read it) shows nothing. */
export function baseNoticeKind(
  outside: BaseOutside | null | undefined,
  {
    enabled = BASE_REWARD_NOTICE_27,
    localMajor = null,
  }: { enabled?: boolean; localMajor?: number | null } = {},
): BaseNoticeKind | null {
  if (!enabled || !outside) return null;
  if (outside.code === 'base-app-attest') return 'app-attest';
  if (outside.major != null && outside.major >= MACOS_FOR_BASE) return null;
  if (localMajor != null && localMajor >= MACOS_FOR_BASE) return null;
  return 'macos27';
}

/** The status line's reason and sentence for a notice (lib/guardian-why.ts BaseNotice). */
export function statusNotice(
  outside: BaseOutside | null | undefined,
  options: { enabled?: boolean; localMajor?: number | null } = {},
): { kind: BaseNoticeKind; reason: string; summary: string } | null {
  const kind = baseNoticeKind(outside, options);
  if (!kind || !outside) return null;
  return kind === 'macos27'
    ? { kind, reason: statusReason, summary: outside.words ?? statusSentence }
    : {
        kind,
        reason: appAttestReason,
        summary: outside.words ?? appAttestSentence,
      };
}

// ---- Overview's weekly card --------------------------------------------------------------

/** When "Not now" was pressed (epoch seconds), per browser: the card comes back a week later. */
export const CARD_DISMISSED_KEY = 'bloomgauge.macos27Card.dismissedAt';
export const CARD_AGAIN_SECONDS = 7 * 86400;

export function readDismissedAt(raw: string | null | undefined): number | null {
  const at = raw == null || raw === '' ? NaN : Number(raw);
  return Number.isFinite(at) && at > 0 ? at : null;
}

/** The card shows unless "Not now" was pressed within the last week. A press dated more than
 * a day ahead of this clock (the clock moved back) doesn't hide it. */
export function cardDue(dismissedAt: number | null, now: number): boolean {
  if (dismissedAt == null || !Number.isFinite(now)) return true;
  if (dismissedAt > now + 86400) return true;
  return now - dismissedAt >= CARD_AGAIN_SECONDS;
}
