'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  MAX_ADD,
  addBody,
  addLine,
  addedRows,
  foundRows,
  notReady,
  parseList,
  readJob,
  readyRows,
  selectAll,
  skippedLine,
  tickCap,
  toggle,
  type Job,
} from '@/lib/find-macs';
import { recordSupportIssue } from '@/lib/support-issues';
import { FoldRow } from './std-rows';

/** One call to the dashboard Mac's Mac-connection endpoint (native/bulk_macs.py). */
async function call(body: Record<string, unknown>): Promise<Job | null> {
  const response = await fetch('/api/machines', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'machines',
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  const value: unknown = await response.json().catch(() => null);
  const error = (value as { error?: unknown } | null)?.error;
  if (!response.ok)
    throw Error(
      typeof error === 'string'
        ? error
        : 'Could not reach BloomGauge on this Mac. Try again.',
    );
  const job = readJob(value);
  // Asking for the last job may find none; every other call returns the job it started.
  if (!job && body.action !== 'discover-status')
    throw Error('Update BloomGauge on this Mac to add Macs together.');
  return job;
}

const memory = (gb: number | null) => (gb ? `${Math.round(gb)} GB` : '');

/** More Macs: "Find Macs on my Tailscale network". The dashboard Mac looks for the Macs on the
 * Tailscale account that have Phone access on, lists the ones that answer, and adds the ticked
 * ones together (up to 100). A pasted list does the same for Macs it cannot find. */
export function FindMacs({
  room,
  onAdded,
}: {
  /** Slots left in My Macs. */
  room: number;
  /** Called when Macs were added, so My Macs reads them. */
  onAdded: () => void;
}) {
  const [job, setJob] = useState<Job | null>(null),
    [picked, setPicked] = useState<Set<string>>(new Set()),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false),
    [list, setList] = useState('');
  const announced = useRef('');
  const cap = tickCap(room);
  const running = job?.state === 'running';

  const start = useCallback(async (body: Record<string, unknown>) => {
    setBusy(true);
    setError('');
    try {
      const next = await call(body);
      if (next) setJob(next);
      if (body.action === 'discover') setPicked(new Set());
    } catch (e) {
      recordSupportIssue('action', 'overview');
      setError(e instanceof Error ? e.message : 'Could not start. Try again.');
    } finally {
      setBusy(false);
    }
  }, []);

  // A search or add that was started before this page opened is picked up once.
  useEffect(() => {
    let alive = true;
    void call({ action: 'discover-status' })
      .then((next) => {
        if (alive && next?.state === 'running') setJob(next);
      })
      .catch(() => undefined);
    return () => void (alive = false);
  }, []);

  // One that is running is read once a second until it ends.
  useEffect(() => {
    if (!running) return;
    let alive = true;
    const timer = setInterval(() => {
      call({ action: 'discover-status' })
        .then((next) => {
          if (alive && next)
            setJob((old) => (old && old.id !== next.id ? old : next));
        })
        .catch((e: unknown) => {
          if (alive)
            setError(e instanceof Error ? e.message : 'Lost the connection.');
        });
    }, 1000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [running]);

  // When an add ends, My Macs reads the new Macs once.
  useEffect(() => {
    if (
      job?.kind === 'add' &&
      job.state !== 'running' &&
      announced.current !== job.id
    ) {
      announced.current = job.id;
      onAdded();
    }
  }, [job, onAdded]);

  const found = foundRows(job);
  const ready = readyRows(found);
  const groups = notReady(found);
  const added = addedRows(job);
  const allTicked =
    ready.length > 0 && picked.size === Math.min(ready.length, cap);
  const pasted = parseList(list);
  const total = job?.total ?? 0;

  return (
    <FoldRow
      className="find-macs"
      label="Find Macs on my Tailscale network"
      line={
        room > 0
          ? `Add up to ${Math.min(MAX_ADD, room)} at once.`
          : 'My Macs is full. Remove a Mac to add another.'
      }
    >
      <p>
        Finds the Macs on your Tailscale account that have Phone access on and
        answer as BloomGauge. Nothing leaves your Tailscale network.
      </p>
      <button
        type="button"
        className="setup-primary"
        disabled={busy || running || room <= 0}
        onClick={() => void start({ action: 'discover' })}
      >
        {running && job?.kind === 'discover' ? (
          <>
            <RefreshCw size={15} />
            Checking {job.done} of {total}…
          </>
        ) : (
          'Find Macs'
        )}
      </button>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {job?.state === 'failed' && (
        <p className="notice" role="alert">
          {job.error}
        </p>
      )}

      {job?.kind === 'discover' && job.state === 'done' && (
        <div className="find-macs-found">
          <output>
            {found.length === 0
              ? 'No other Macs found on your Tailscale network.'
              : ready.length === 0
                ? 'No Mac is ready to add.'
                : `${ready.length} ${ready.length === 1 ? 'Mac is' : 'Macs are'} ready to add.`}{' '}
            {skippedLine(job.skipped)}
          </output>
          {ready.length > 0 && (
            <>
              <label className="find-macs-all">
                <input
                  type="checkbox"
                  checked={allTicked}
                  onChange={() =>
                    setPicked(allTicked ? new Set() : selectAll(found, room))
                  }
                />
                <span>
                  Select all
                  {ready.length > cap ? ` (first ${cap})` : ''}
                </span>
              </label>
              <ul className="find-macs-list">
                {ready.map((r) => {
                  const on = picked.has(r.url as string);
                  return (
                    <li key={r.url}>
                      <label>
                        <input
                          type="checkbox"
                          checked={on}
                          disabled={!on && picked.size >= cap}
                          onChange={() =>
                            setPicked(toggle(picked, r.url as string, room))
                          }
                        />
                        <span className="find-macs-name">{r.name}</span>
                        <span className="find-macs-meta">
                          {[r.chip, memory(r.memoryGB)]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </label>
                    </li>
                  );
                })}
              </ul>
              <button
                type="button"
                className="setup-primary"
                disabled={busy || picked.size === 0}
                onClick={() => void start(addBody(found, picked))}
              >
                {`Add ${picked.size} ${picked.size === 1 ? 'Mac' : 'Macs'}`}
              </button>
            </>
          )}
          {groups.length > 0 && (
            <details className="find-macs-skipped">
              <summary>
                {groups.reduce((n, g) => n + g.rows.length, 0)} not added
              </summary>
              {groups.map((g) => (
                <div key={g.status}>
                  <strong>{g.rows.length}</strong> {g.rows[0].reason ?? ''}
                  <div className="find-macs-hosts">
                    {g.rows
                      .slice(0, 12)
                      .map((r) => r.host)
                      .join(', ')}
                    {g.rows.length > 12
                      ? ` and ${g.rows.length - 12} more`
                      : ''}
                  </div>
                </div>
              ))}
            </details>
          )}
        </div>
      )}

      {job?.kind === 'add' && (
        <div className="find-macs-added">
          {running ? (
            <output>
              <RefreshCw size={15} /> Adding… {job.done} of {total} checked
            </output>
          ) : (
            <>
              <output>{addLine(added)}</output>
              {added.some((r) => r.status !== 'added') && (
                <ul className="find-macs-errors">
                  {added
                    .filter((r) => r.status !== 'added')
                    .map((r) => (
                      <li key={r.url}>
                        <strong>{r.name ?? r.url}</strong> {r.reason}
                      </li>
                    ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}

      <details className="find-macs-paste">
        <summary>Paste a list instead</summary>
        <p>
          One Mac a line: its Phone access address, with a name before it if you
          like. Use this for a Mac on a custom port.
        </p>
        <textarea
          value={list}
          rows={5}
          spellCheck={false}
          placeholder={
            'Rack 1 rack-1.tailnet.ts.net:8443\nrack-2.tailnet.ts.net:8443'
          }
          onChange={(e) => setList(e.target.value)}
          aria-label="Phone access addresses, one Mac a line"
        />
        {pasted.bad.length > 0 && (
          <output className="notice">
            {pasted.bad.length === 1
              ? '1 line has no Tailscale address and is skipped.'
              : `${pasted.bad.length} lines have no Tailscale address and are skipped.`}
          </output>
        )}
        {pasted.peers.length > MAX_ADD && (
          <output className="notice">
            Only the first {MAX_ADD} are added at once.
          </output>
        )}
        <button
          type="button"
          className="setup-primary"
          disabled={busy || running || room <= 0 || pasted.peers.length === 0}
          onClick={() =>
            void start({
              action: 'add-many',
              peers: pasted.peers.slice(0, MAX_ADD),
            })
          }
        >
          {`Add ${Math.min(pasted.peers.length, MAX_ADD)} ${pasted.peers.length === 1 ? 'Mac' : 'Macs'}`}
        </button>
      </details>
    </FoldRow>
  );
}
