'use client';
import { useEffect, useState } from 'react';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { num, shortModel } from './shared';
import { useScreenActive } from './app-navigation';
import { FoldRow, StdRows } from './std-rows';
import { usePageVisible } from '@/lib/use-page-visibility';
import { startChartPolling } from '@/lib/chart-polling';

export type SessionReputation = {
  status: string;
  since: number;
  asOf: number;
  baselineReason: string;
  // Null from Darkbloom 0.9.10, which no longer sends a score.
  scoreStart: number | null;
  scoreNow: number | null;
  scoreChange: number | null;
  totalJobs: number | null;
  successfulJobs: number | null;
  failedJobs: number | null;
  uptimeSeconds: number | null;
  challengesPassed: number | null;
  challengesFailed: number | null;
};
export type ProviderSession = {
  performance?: {
    status: string;
    detail: string;
    seconds: number;
    requests: number | null;
    tokens: number | null;
    requestsPartial?: boolean;
    tokensPartial?: boolean;
    since: number | null;
    segmentStartedAt: number | null;
  };
  id: number;
  label: string;
  status: string;
  models: string[];
  startedAt: number;
  providerStartedAt: number;
  countersSince: number;
  requestsSince: number | null;
  tokensSince: number | null;
  counterScope: string;
  startReason: string;
  endedAt: number | null;
  endReason: string | null;
  lastSeenAt: number;
  durationSeconds: number;
  requests: number | null;
  tokens: number | null;
  reputation: SessionReputation | null;
};
export const sessionStamp = (at: number | null | undefined) =>
  at == null
    ? '—'
    : new Date(at * 1000).toLocaleString([], {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
        second: '2-digit',
      });
export const sessionDuration = (seconds: number | null | undefined) =>
  seconds == null
    ? '—'
    : `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
const reasons: Record<string, string> = {
  first_observed: 'Tracking began',
  service_restarted: 'Service restarted',
  model_changed: 'Model selection changed',
  counter_reset: 'Provider counters reset',
  service_resumed: 'Service resumed',
  service_stopped: 'Service stopped',
  identity_changed: 'Account or device changed',
  identity_unavailable: 'Account unavailable',
};

export function ProviderSessionPanel({
  session,
  paused,
}: {
  session: ProviderSession | null;
  paused: boolean;
}) {
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  const sessionId = session?.id ?? null;
  // Open: this panel only mounts once Activity's closed "Sessions" row is opened.
  const [expanded, setExpanded] = useState(true);
  const [saved, setSaved] = useState<{
    sessionId: number | null;
    recent: ProviderSession[];
  } | null>(null);
  const recent = saved?.sessionId === sessionId ? saved.recent : [];
  const [error, setError] = useState('');
  useEffect(() => {
    if (
      !expanded ||
      !active ||
      !pageVisible ||
      (paused && saved?.sessionId === sessionId)
    )
      return;
    return startChartPolling({
      load: async (signal) => {
        const response = await fetch('/api/sessions', {
          cache: 'no-store',
          signal,
        });
        if (!response.ok)
          throw Error(
            'Session history is unavailable. Retrying automatically.',
          );
        const data = (await response.json()) as { recent: ProviderSession[] };
        if (
          !Array.isArray(data?.recent) ||
          data.recent.some(
            (row) =>
              !row ||
              !Number.isFinite(row.id) ||
              typeof row.label !== 'string' ||
              !Array.isArray(row.models) ||
              row.models.some((model) => typeof model !== 'string'),
          )
        )
          throw Error(
            'Session history returned an incomplete response. Retrying automatically.',
          );
        return data.recent;
      },
      onValue: (rows) => {
        setSaved({ sessionId, recent: rows });
        setError('');
      },
      onError: (error) => setError(error.message),
      intervalMs: 5000,
      repeat: !paused,
    });
    // A received snapshot is intentionally not a polling dependency.
  }, [expanded, paused, sessionId, active, pageVisible]);
  return (
    <section
      className="panel provider-session-panel"
      aria-label="Provider reporting session"
    >
      <div className="provider-session-heading">
        <strong>{session?.label ?? 'Provider session'}</strong>
        <span
          className={`status-pill ${session?.status === 'active' && session.performance?.status === 'counting' ? 'good' : session?.status === 'stale' ? 'warn' : ''}`}
        >
          {paused
            ? 'View paused'
            : session?.status === 'active'
              ? session.performance?.status === 'counting'
                ? 'Counting time serving'
                : session.performance?.status === 'partial'
                  ? 'Counting loaded model'
                  : 'Counting paused'
              : session?.status === 'ended'
                ? 'Ended'
                : 'Awaiting fresh readings'}
        </span>
        <span>
          {session?.models.map(shortModel).join(' + ') ||
            'No verified session yet'}
        </span>
      </div>
      {session && (
        <p className="provider-session-meta">
          {session.counterScope === 'observed' ? 'Observed from' : 'Started'}{' '}
          {sessionStamp(session.startedAt)}
          {session.endedAt != null
            ? ` · End detected ${sessionStamp(session.endedAt)}`
            : ''}
          {' · '}
          {sessionDuration(session.durationSeconds)} elapsed ·{' '}
          {sessionDuration(session.performance?.seconds)} serving counted
          {' · '}
          {reasons[session.endReason ?? session.startReason] ??
            'Provider session'}
        </p>
      )}
      <p className="footnote">
        {session?.performance?.detail ??
          'Counting starts when the model is verified ready.'}{' '}
        A stop, restart or new model set starts a new session. Idle time serving
        counts; loading doesn’t.
        {session?.status === 'stale'
          ? ' Last confirmed counts are held while the service state is uncertain.'
          : ''}
      </p>
      <StdRows foot>
        <FoldRow
          label="Recent sessions"
          line="The last 20 on this Mac"
          open={expanded}
          onToggle={setExpanded}
          className="session-history-fold"
        >
          {error && (
            <p className="footnote" role="status">
              {error}{' '}
              {recent.length > 0 ? 'Showing the last received history.' : ''}
            </p>
          )}
          {!error && saved?.sessionId !== sessionId && (
            <p className="footnote" role="status">
              Loading saved sessions…
            </p>
          )}
          <Table className="session-history-table">
            <TableHeader>
              <TableRow>
                <TableHead>Session / models</TableHead>
                <TableHead>Period</TableHead>
                <TableHead>Requests served</TableHead>
                <TableHead>Output tokens</TableHead>
                <TableHead>Reputation change</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {recent.map((row) => (
                <TableRow key={row.id}>
                  <TableCell>
                    <strong>{row.label}</strong>
                    <small>{row.models.map(shortModel).join(' + ')}</small>
                  </TableCell>
                  <TableCell data-label="Period">
                    {sessionStamp(row.startedAt)}
                    <small>
                      {row.endedAt != null
                        ? `Ended ${sessionStamp(row.endedAt)}`
                        : row.status === 'active'
                          ? 'Active'
                          : 'Last known session · stale'}
                    </small>
                    <small>
                      {sessionDuration(row.durationSeconds)} elapsed ·{' '}
                      {sessionDuration(row.performance?.seconds)} serving
                    </small>
                  </TableCell>
                  <TableCell data-label="Requests served">
                    {row.performance?.requestsPartial &&
                    row.performance.requests != null
                      ? '≥ '
                      : ''}
                    {num(row.performance?.requests)}
                    <small>
                      {row.performance
                        ? `Counted from ${sessionStamp(row.performance.since)}`
                        : 'Earlier readiness unverified'}
                    </small>
                    {row.performance?.requestsPartial && (
                      <small>Partial counter coverage</small>
                    )}
                  </TableCell>
                  <TableCell data-label="Output tokens">
                    {row.performance?.tokensPartial &&
                    row.performance.tokens != null
                      ? '≥ '
                      : ''}
                    {num(row.performance?.tokens)}
                    {row.performance?.tokensPartial && (
                      <small>Partial counter coverage</small>
                    )}
                  </TableCell>
                  <TableCell data-label="Reputation change">
                    {row.reputation?.scoreChange != null
                      ? `${row.reputation.scoreChange >= 0 ? '+' : ''}${num(row.reputation.scoreChange, 1)} points`
                      : row.reputation
                        ? `${num(row.reputation.totalJobs)} jobs · ${num(row.reputation.failedJobs)} failed`
                        : '—'}
                    <small>
                      {row.reputation
                        ? `Observed from ${sessionStamp(row.reputation.since)}`
                        : 'No matched reputation readings'}
                    </small>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <p className="footnote">
            Counters use verified time serving. Paid credits and account
            earnings keep their own date ranges.
          </p>
        </FoldRow>
      </StdRows>
    </section>
  );
}
