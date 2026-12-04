/**
 * Top accounts (Analysis › Network since 1.63; More > Network fleet in 1.62): Darkbloom's public 24-hour leaderboard,
 * read through GET /api/public-leaderboard (native/public_leaderboard.py). Pseudonyms only, with
 * account-level totals across all models: what an account earned, not what a model pays. The idea
 * is Ben Buschmann's leaderboard page (darkbloom.benbuschmann.com/leaderboard).
 *
 * This file reads the answer and arranges it for the page: no React, so it runs under
 * `node --test`.
 */
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

export type Account = {
  rank: number;
  name: string;
  /** Dollars earned in the last 24 hours (inference work plus any base reward). */
  earned: number;
  tokens: number | null;
  jobs: number | null;
};

export type Leaderboard = {
  status: 'ok' | 'stale' | 'missing';
  /** The Mac's clock when it answered. */
  at: number;
  /** When Darkbloom built the ranking (seconds), null if it did not say. */
  updatedAt: number | null;
  entries: Account[];
};

/** GET /api/public-leaderboard read defensively: null unless it is ours; a malformed row is left
 * out, never read as 0. */
export function readLeaderboard(value: unknown): Leaderboard | null {
  if (
    !record(value) ||
    !finite(value.at) ||
    !Array.isArray(value.entries) ||
    (value.status !== 'ok' &&
      value.status !== 'stale' &&
      value.status !== 'missing')
  )
    return null;
  const entries: Account[] = [];
  for (const row of value.entries) {
    if (
      !record(row) ||
      !finite(row.rank) ||
      typeof row.name !== 'string' ||
      !row.name ||
      !finite(row.earned) ||
      row.earned < 0
    )
      continue;
    entries.push({
      rank: row.rank,
      name: row.name,
      earned: row.earned,
      tokens: finite(row.tokens) && row.tokens >= 0 ? row.tokens : null,
      jobs: finite(row.jobs) && row.jobs >= 0 ? row.jobs : null,
    });
  }
  entries.sort((a, b) => a.rank - b.rank);
  return {
    status: value.status,
    at: value.at,
    updatedAt: finite(value.updatedAt) ? value.updatedAt : null,
    entries,
  };
}

/** The accounts whose pseudonym contains the typed text (any case); everything when it is blank. */
export function filterAccounts(entries: readonly Account[], query: string) {
  const q = query.trim().toLowerCase();
  return q ? entries.filter((e) => e.name.toLowerCase().includes(q)) : entries;
}

/** Dollars: cents from $10, a tenth of a cent below, so a small account is not shown as $0. */
export function earnedText(v: number) {
  if (v >= 10)
    return `$${v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  return `$${v.toFixed(v >= 0.1 ? 2 : 3)}`;
}

/** 813,738,786 → "814M"; under a thousand as is; null → a dash. */
export function countText(v: number | null) {
  if (v == null) return '–';
  const abs = Math.abs(v);
  if (abs >= 1e9) return `${(v / 1e9).toFixed(abs >= 1e10 ? 0 : 1)}B`;
  if (abs >= 1e6) return `${(v / 1e6).toFixed(abs >= 1e8 ? 0 : 1)}M`;
  // One "k" case across Analysis (Network now's 669k, Activity's 365k).
  if (abs >= 1e4) return `${Math.round(v / 1e3)}k`;
  return Math.round(v).toLocaleString('en-US');
}

/** How many rows show before the viewer asks for all. */
export const TOP_SHOWN = 10;
