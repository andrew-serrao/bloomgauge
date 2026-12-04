/**
 * The Macs table on the Network page ("Explore provider directory"): which rows show. Without a
 * search it is the busiest 15, or all of them on request; typing searches every Mac, so a chip or
 * a model finds its rows without opening the whole list. The search box follows Ben Buschmann's
 * provider page (darkbloom.benbuschmann.com/providers), which finds a Mac by chip or model.
 *
 * No React, so it runs under `node --test`.
 */
export type DirectoryRow = {
  id?: string;
  chip?: string;
  hardware_chip?: string;
  current_model?: string;
  models?: string[];
  trust_level?: string;
};

export const BUSIEST_SHOWN = 15;

const busiest = <T extends { tokens_generated?: number }>(rows: readonly T[]) =>
  [...rows].sort(
    (a, b) => (b.tokens_generated ?? 0) - (a.tokens_generated ?? 0),
  );

/** A row matches when every word typed is part of its id, chip, current model, any model it
 * holds or its trust level, in any case. */
export function matchesDirectory(row: DirectoryRow, query: string) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = [
    row.id,
    row.chip,
    row.hardware_chip,
    row.current_model,
    ...(Array.isArray(row.models) ? row.models : []),
    row.trust_level,
  ]
    .filter((v): v is string => typeof v === 'string')
    .join(' ')
    .toLowerCase();
  return words.every((w) => text.includes(w));
}

/** The rows to draw: a search shows every match, busiest first; else all (`all`) or the busiest
 * 15. `matches` counts the search's hits, so the page can say when there are none. */
export function directoryRows<
  T extends DirectoryRow & { tokens_generated?: number },
>(
  providers: readonly T[],
  query: string,
  all: boolean,
): { rows: T[]; searching: boolean } {
  const searching = query.trim() !== '';
  if (searching)
    return {
      rows: busiest(providers.filter((p) => matchesDirectory(p, query))),
      searching,
    };
  return {
    rows: all ? [...providers] : busiest(providers).slice(0, BUSIEST_SHOWN),
    searching,
  };
}
