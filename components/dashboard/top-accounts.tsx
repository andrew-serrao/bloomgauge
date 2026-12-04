'use client';
import { useEffect, useMemo, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  TOP_SHOWN,
  countText,
  earnedText,
  filterAccounts,
  readLeaderboard,
  type Leaderboard,
} from '@/lib/top-accounts';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import './top-accounts.css';

const BEN_URL = 'https://darkbloom.benbuschmann.com/';
// Darkbloom's ranking is rebuilt every few minutes and the Mac keeps it ten: look at it that often.
const REFRESH_MS = 600000;
const RETRY_MS = 10000;
const TIMEOUT_MS = 45000;

/** Darkbloom's public 24-hour leaderboard (GET /api/public-leaderboard), read while `enabled`. */
function useLeaderboard(enabled: boolean, paused: boolean) {
  const [board, setBoard] = useState<Leaderboard | null>(null);
  const [error, setError] = useState('');
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  useEffect(() => {
    if (!enabled || !active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch('/api/public-leaderboard', {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('The leaderboard could not be loaded.');
        const value = readLeaderboard(await res.json());
        if (!value) throw Error('The leaderboard came back incomplete.');
        return value;
      },
      onValue: (value) => {
        setBoard(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: REFRESH_MS,
      timeoutMs: TIMEOUT_MS,
      retryMs: RETRY_MS,
      repeat: !paused,
    });
  }, [enabled, active, pageVisible, paused]);
  return { board, error };
}

export function TopAccounts({
  enabled,
  paused,
  bare = false,
}: {
  enabled: boolean;
  paused: boolean;
  /** Inside the Network's "Top accounts" fold, which names it: no title of its own. */
  bare?: boolean;
}) {
  const { board, error } = useLeaderboard(enabled, paused);
  const [query, setQuery] = useState('');
  const [all, setAll] = useState(false);
  const found = useMemo(
    () => (board ? filterAccounts(board.entries, query) : []),
    [board, query],
  );
  // A typed filter searches all 200; without one the block shows the top few.
  const searching = query.trim() !== '';
  const rows = all || searching ? found : found.slice(0, TOP_SHOWN);
  const none = board && !board.entries.length;
  return (
    <section
      className="panel top-accounts"
      aria-label="Top accounts"
      hidden={!enabled}
    >
      {!bare && (
        <div className="panel-heading">
          <div>
            <h2>Top accounts</h2>
          </div>
        </div>
      )}
      <p className="analysis-compare-explain">
        Darkbloom’s public ranking of each account’s 24-hour earnings, across
        all its Macs and models. Names are pseudonyms.
      </p>
      {!board ? (
        <output className="analysis-compare-note">{error || 'Loading…'}</output>
      ) : none ? (
        <output className="analysis-compare-note">
          Darkbloom’s leaderboard is not available right now. Trying again.
        </output>
      ) : (
        <>
          {board.status === 'stale' && (
            <output className="analysis-compare-note">
              Showing the last ranking read
              {board.updatedAt
                ? ` (${new Date(board.updatedAt * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })})`
                : ''}
              . Darkbloom is not answering.
            </output>
          )}
          <label className="top-accounts-filter">
            <span className="sr-only">Filter by account name</span>
            <input
              type="search"
              value={query}
              placeholder="Filter by account name"
              autoComplete="off"
              spellCheck={false}
              maxLength={80}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <div className="top-accounts-scroll">
            <table className="top-accounts-table">
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">Account</th>
                  <th scope="col" className="num">
                    Earned
                  </th>
                  <th scope="col" className="num">
                    Jobs
                  </th>
                  <th scope="col" className="num">
                    Tokens
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.rank}>
                    <td className="num">{a.rank}</td>
                    <th scope="row">{a.name}</th>
                    <td className="num">{earnedText(a.earned)}</td>
                    <td className="num">{countText(a.jobs)}</td>
                    <td className="num">{countText(a.tokens)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {searching && !found.length && (
            <output className="analysis-compare-note">
              No account in the top {board.entries.length} matches.
            </output>
          )}
          {!searching && board.entries.length > TOP_SHOWN && (
            <button
              type="button"
              className="top-accounts-more"
              aria-expanded={all}
              onClick={() => setAll(!all)}
            >
              {all
                ? `Show top ${TOP_SHOWN}`
                : `Show all ${board.entries.length}`}
            </button>
          )}
        </>
      )}
      <p className="analysis-compare-note">
        Idea from{' '}
        <a href={BEN_URL} target="_blank" rel="noopener noreferrer">
          Ben Buschmann’s Darkbloom leaderboard&nbsp;↗
        </a>
      </p>
    </section>
  );
}
