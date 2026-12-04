// Setup's requirement checks: can this Mac earn with Darkbloom? (GET /api/setup facts.)
// Darkbloom needs Apple Silicon and 48 GB or more for new Macs. It still accepts macOS 26,
// but there its setup adds a device-management profile, which Darkbloom is retiring; on
// macOS 27 it doesn't. Andrew (Sep 30): send Macs below 27 to Software Update first.
// Darkbloom 0.9.18 (#1344, Oct 7): new providers are routed only on macOS 27 or later. With
// lib/macos27.ts NEW_SETUP_REQUIRES_27 on (the caller passes it as `requires27`), a new
// provider's macOS check fails below 27 (work/onboarding-2026-09-30/MACOS27.md).

export const MIN_MEMORY_GB = 48;
export const RECOMMENDED_MACOS = 27;
export const MIN_MACOS = 26;
/** The new-provider minimum with NEW_SETUP_REQUIRES_27 on. */
export const NEW_PROVIDER_MIN_MACOS = 27;
/** BK Onboarding's words (Oct 7): the macOS check on 26 or lower, before any download. */
export const MACOS27_UPDATE_FIRST =
  'Update to macOS 27 first. Darkbloom only sends work to new Macs on macOS 27 or later.';
/** The macOS check's requirement chip. */
export const MACOS27_REQUIREMENT = 'macOS 27 or later';

/** The lowest macOS a NEW provider can set up on. */
export const newProviderMinMacOS = (requires27: boolean) =>
  requires27 ? NEW_PROVIDER_MIN_MACOS : MIN_MACOS;

export type RequirementStatus = 'good' | 'warn' | 'bad' | 'unknown';
export type Requirement = {
  id: 'chip' | 'memory' | 'macos';
  status: RequirementStatus;
  title: string;
  detail: string;
  /** Somewhere to go next (under 48 GB: Darkbloom's earnings calculator). */
  link?: { href: string; label: string };
  /** The requirement, as a chip beside the title ("macOS 27 or later"). */
  need?: string;
};
/** Darkbloom's own page for a Mac under 48 GB (darkbloom_setup.EARN_URL). */
export const EARN_URL = 'https://console.darkbloom.dev/earn';
export const EARN_LABEL = 'Open the earnings calculator';
export type MacFacts = {
  architecture?: string | null;
  chip?: string | null;
  macOS?: string | null;
  memoryGB?: number | null;
  /** Darkbloom is already on this Mac (its setup, and any profile, are behind it). */
  darkbloomInstalled?: boolean;
};
export type MacRequirements = {
  rows: Requirement[];
  /** Show "Open Software Update": 'required' below macOS 26, 'recommended' on 26; with
   * `requires27` and no Darkbloom yet, 'required' on 26 or lower. */
  softwareUpdate: 'required' | 'recommended' | null;
  /** Darkbloom can run here (Apple Silicon, 48 GB+, macOS 26+). Unknown counts as yes. With
   * `requires27` and no Darkbloom yet: Apple Silicon and 48 GB+, once macOS is updated (the
   * chooser stays, and Software Update is setup's main button until then). */
  canEarn: boolean;
};

/** "26.6" -> 26; anything unreadable -> null. */
export function macOSMajor(version: string | null | undefined): number | null {
  const match = /^(\d{1,3})(?:\.\d{1,3}){0,2}$/.exec(version?.trim() ?? '');
  return match ? Number(match[1]) : null;
}

const viewer = 'BloomGauge still works as a viewer.';

/** At or below this, a Mac almost never has room to load a model (Andrew, Oct 3: "less than
 * 24gb they're kneecapped"). */
export const TINY_MEMORY_GB = 24;

/** What a Mac under 48 GB can expect (BK Onboarding copy, beta 52). No $ figures: pay moves. */
export function smallMemoryDetail(gb: number, installed: boolean): string {
  if (gb <= TINY_MEMORY_GB)
    return installed
      ? `Darkbloom accepted this Mac earlier, but with ${TINY_MEMORY_GB} GB or less it almost never has room to load a model, so expect little or no earnings. BloomGauge shows you what it does.`
      : `Darkbloom needs ${MIN_MEMORY_GB} GB or more for new Macs. With ${TINY_MEMORY_GB} GB or less, a Mac almost never has room to load a model, so it would earn little or nothing. ${viewer}`;
  return installed
    ? `Darkbloom accepted this Mac earlier, but with under ${MIN_MEMORY_GB} GB only small models fit, and they pay very little. BloomGauge shows you what it does.`
    : `Darkbloom needs ${MIN_MEMORY_GB} GB or more for new Macs. Below that, only small models fit, and they pay very little. ${viewer}`;
}

/** The setup card's line for a Mac under 48 GB (null at 48 GB or more, or unknown). */
export const smallMemoryNote = (
  memoryGB: number | null | undefined,
  installed = false,
) =>
  typeof memoryGB === 'number' &&
  Number.isFinite(memoryGB) &&
  memoryGB > 0 &&
  Math.round(memoryGB) < MIN_MEMORY_GB
    ? `This Mac has ${Math.round(memoryGB)} GB of memory. ${smallMemoryDetail(Math.round(memoryGB), installed)}`
    : null;

/** `requires27`: lib/macos27.ts NEW_SETUP_REQUIRES_27 (the caller passes it). It changes the
 * macOS check for a Mac without Darkbloom only; one already set up keeps today's rule. */
export function macRequirements(
  facts: MacFacts,
  { requires27 = false }: { requires27?: boolean } = {},
): MacRequirements {
  const arch = facts.architecture || null;
  const chipGood = arch === 'arm64';
  const chip: Requirement = {
    id: 'chip',
    status: !arch ? 'unknown' : chipGood ? 'good' : 'bad',
    title: facts.chip || (chipGood || !arch ? 'Apple Silicon' : 'Intel Mac'),
    detail: !arch
      ? 'Checking the chip…'
      : chipGood
        ? 'Darkbloom needs Apple Silicon.'
        : `Darkbloom needs an Apple Silicon Mac. ${viewer}`,
  };
  const gb =
    typeof facts.memoryGB === 'number' &&
    Number.isFinite(facts.memoryGB) &&
    facts.memoryGB > 0
      ? Math.round(facts.memoryGB)
      : null;
  const memory: Requirement = {
    id: 'memory',
    status: gb == null ? 'unknown' : gb >= MIN_MEMORY_GB ? 'good' : 'bad',
    title: gb == null ? 'Memory' : `${gb} GB memory`,
    detail:
      gb == null
        ? 'Checking memory…'
        : gb >= MIN_MEMORY_GB
          ? `Darkbloom needs ${MIN_MEMORY_GB} GB or more.`
          : smallMemoryDetail(gb, !!facts.darkbloomInstalled),
    ...(gb != null && gb < MIN_MEMORY_GB
      ? { link: { href: EARN_URL, label: EARN_LABEL } }
      : {}),
  };
  const major = macOSMajor(facts.macOS);
  const version = facts.macOS?.trim() || '';
  // A new provider with the macOS 27 rule on: below 27 the check fails, and updating fixes it.
  if (requires27 && !facts.darkbloomInstalled) {
    const macos: Requirement = {
      id: 'macos',
      status:
        major == null
          ? 'unknown'
          : major >= NEW_PROVIDER_MIN_MACOS
            ? 'good'
            : 'bad',
      title: major == null ? 'macOS' : `macOS ${version}`,
      detail:
        major == null
          ? 'Checking macOS…'
          : major >= NEW_PROVIDER_MIN_MACOS
            ? 'Darkbloom approves this Mac with Apple’s App Attest. No profile to install.'
            : MACOS27_UPDATE_FIRST,
      need: MACOS27_REQUIREMENT,
    };
    return {
      rows: [chip, memory, macos],
      softwareUpdate:
        major != null && major < NEW_PROVIDER_MIN_MACOS ? 'required' : null,
      canEarn: chip.status !== 'bad' && memory.status !== 'bad',
    };
  }
  const macos: Requirement = {
    id: 'macos',
    status:
      major == null
        ? 'unknown'
        : major >= RECOMMENDED_MACOS
          ? 'good'
          : major >= MIN_MACOS
            ? 'warn'
            : 'bad',
    title: major == null ? 'macOS' : `macOS ${version}`,
    detail:
      major == null
        ? 'Checking macOS…'
        : major >= RECOMMENDED_MACOS
          ? 'Darkbloom approves this Mac with Apple’s App Attest. No profile to install.'
          : major >= MIN_MACOS
            ? facts.darkbloomInstalled
              ? 'Gets paid requests for now, but no base reward below macOS 27. Update when you can: Darkbloom is retiring the device-management profile that macOS 26 needs.'
              : 'Gets paid requests for now, but no base reward below macOS 27. Update first: Darkbloom’s setup then skips the device-management profile step.'
            : `Update macOS first: Darkbloom needs macOS ${MIN_MACOS} or later (${RECOMMENDED_MACOS} recommended). ${viewer}`,
  };
  return {
    rows: [chip, memory, macos],
    softwareUpdate:
      major == null || major >= RECOMMENDED_MACOS
        ? null
        : major >= MIN_MACOS
          ? 'recommended'
          : 'required',
    canEarn:
      chip.status !== 'bad' &&
      memory.status !== 'bad' &&
      macos.status !== 'bad',
  };
}

export const SOFTWARE_UPDATE_URL =
  'x-apple.systempreferences:com.apple.Software-Update-Settings.extension';
