/**
 * What this Mac's shared detailed usage data feeds (Andrew, Oct 30: "show it in even more obvious
 * places"). The Mac reads the public pay file's `network` counts (native/shared_pay.py network,
 * collector network_counts, sent with GET /api/activity-sharing): per Mac type and per chip, how
 * many Macs shared paid hours and how many Macs' estimates used a shared figure in the last day.
 * Counts under 3 are left out by the service. The same words for every chip; numbers only, no
 * claim that anyone earns more. "Other Macs" leaves this Mac out when its own estimate used it.
 *
 * Shown in: More → Settings → Privacy (under the switch), Overview (under Expected pay), the
 * estimate tag's step 2 line and the menu bar panel. No React, so it runs under `node --test`.
 */

type Pair = [number | null, number | null];

export type NetworkCounts = {
  /** The figure this Mac's hours go into: its exact type's, else its chip's, else none yet. */
  feeds: 'type' | 'chip' | null;
  type: Pair;
  chip: Pair;
  solid: number;
  hours: number;
  chipName: string;
  memoryGb: number;
  sharing: boolean;
  selfUsed: boolean;
};

const count = (v: unknown) => (typeof v === 'number' && Number.isInteger(v) && v >= 0 ? v : null);
const pair = (v: unknown): Pair | null =>
  Array.isArray(v) && v.length === 2 ? [count(v[0]), count(v[1])] : null;

export function readNetworkCounts(value: unknown): NetworkCounts | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  const type = pair(v.type),
    chip = pair(v.chip);
  if (
    !type ||
    !chip ||
    !(v.feeds === 'type' || v.feeds === 'chip' || v.feeds === null) ||
    typeof v.solid !== 'number' ||
    typeof v.hours !== 'number' ||
    typeof v.chipName !== 'string' ||
    typeof v.memoryGb !== 'number'
  )
    return null;
  return {
    feeds: v.feeds,
    type,
    chip,
    solid: v.solid,
    hours: v.hours,
    chipName: v.chipName,
    memoryGb: v.memoryGb,
    sharing: v.sharing === true,
    selfUsed: v.selfUsed === true,
  };
}

const typeName = (c: NetworkCounts) => `${c.chipName} ${c.memoryGb} GB`;
const fedName = (c: NetworkCounts) => (c.feeds === 'type' ? typeName(c) : c.chipName);
const fed = (c: NetworkCounts): Pair => (c.feeds === 'type' ? c.type : c.chip);
const macs = (n: number) => (n === 1 ? '1 Mac' : `${n} Macs`);

/** Macs other than this one that used the figure, or null when the count was left out (under 3). */
export function otherUsers(c: NetworkCounts): number | null {
  const used = fed(c)[1];
  return used === null ? null : Math.max(0, used - (c.selfUsed ? 1 : 0));
}

function usedSentence(c: NetworkCounts) {
  const others = otherUsers(c);
  if (others === null) return 'Fewer than 3 Macs used it in the last day.';
  if (others === 0) return 'No other Mac used it in the last day.';
  return `In the last day, ${others === 1 ? '1 other Mac' : `${others} other Macs`} used that real pay figure instead of a list-price guess.`;
}

export type PrivacyLine = {
  state: 'live' | 'building';
  pill: string;
  text: string;
  /** The bar toward a solid figure for this Mac's type; null when its count was left out. */
  progress: { share: number; label: string } | null;
};

/** The line under the Privacy switch, while it is on. */
export function privacyLine(c: NetworkCounts | null): PrivacyLine | null {
  if (!c || !c.sharing) return null;
  const [typeSharing] = c.type,
    [chipSharing] = c.chip;
  const progress =
    typeSharing === null
      ? null
      : {
          share: Math.min(1, typeSharing / c.solid),
          label: `${typeSharing} of ${c.solid} sharing Macs for a solid ${typeName(c)} figure`,
        };
  if (c.feeds === 'type')
    return {
      state: 'live',
      pill: 'Feeding a pay figure',
      text: `${typeSharing === null ? `This Mac helps set the ${typeName(c)} pay figure.` : `This Mac is 1 of ${typeSharing} ${typeName(c)} Macs sharing.`} ${usedSentence(c)}`,
      progress,
    };
  if (c.feeds === 'chip')
    return {
      state: 'live',
      pill: 'Feeding a pay figure',
      text: `There is no ${typeName(c)} figure right now, so this Mac feeds the ${c.chipName} figure${chipSharing === null ? '' : `, shared by ${macs(chipSharing)}`}. ${usedSentence(c)}`,
      progress,
    };
  return {
    state: 'building',
    pill: 'Building',
    text: `${chipSharing === null ? 'There' : `${chipSharing} ${c.chipName} Macs share paid hours, but there`} is no shared ${c.chipName} pay figure right now. This Mac’s paid hours count toward one.`,
    progress,
  };
}

/** One line under Expected pay on Overview, while sharing is on. */
export function overviewLine(c: NetworkCounts | null): string | null {
  if (!c || !c.sharing) return null;
  if (!c.feeds)
    return `No shared ${c.chipName} pay figure right now. Your shared paid hours count toward one.`;
  const sharing = fed(c)[0];
  const others = otherUsers(c);
  const first =
    sharing === null
      ? `Your shared hours help set the ${fedName(c)} pay figure.`
      : `${sharing} ${fedName(c)} Macs share pay hours, this one included.`;
  const second =
    others === null
      ? ''
      : others === 0
        ? ' No other Mac used that figure in the last day.'
        : ` ${macs(others)} used that figure in the last day.`;
  return first + second;
}

/** Added to the estimate tag's step 2 line ("Macs like yours, real pay"): who stands behind the
 * figure when it is in use, and what would start it when it is missing for want of Macs. Null
 * otherwise (missing for another reason: the default words stay). Shown with sharing on or off. */
export function stepTwoNote(c: NetworkCounts | null, state: 'using' | 'missing' | 'below'): string | null {
  if (!c) return null;
  if (state === 'using' && c.feeds) {
    const sharing = fed(c)[0];
    return `${sharing === null ? `${fedName(c)} Macs that share detailed usage data set this figure.` : `${sharing} ${fedName(c)} Macs shared paid hours in the last day, on all models.`} Sharing is what makes this step possible.`;
  }
  if (state === 'missing' && !c.feeds)
    return `No ${c.chipName} Mac shared real pay on it lately. Each Mac that shares detailed usage data brings this step closer.`;
  return null;
}

/** The menu bar panel's one line, while sharing is on. */
export function menubarLine(c: NetworkCounts | null): string | null {
  if (!c || !c.sharing) return null;
  if (!c.feeds) return `Shared pay: no ${c.chipName} figure yet`;
  const sharing = fed(c)[0],
    others = otherUsers(c);
  return `Shared pay: ${sharing === null ? fedName(c) : `${sharing} ${fedName(c)} Macs`}${others ? ` · used by ${others} other${others === 1 ? '' : 's'} in 24 h` : ''}`;
}
