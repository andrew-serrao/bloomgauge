'use client';
import { useEffect, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { paceCents } from '@/lib/earnings-pulse';
import {
  GROUPS,
  GROUP_LABEL,
  NO_QUERY,
  STATUS_WORDS,
  defaultDir,
  filtered,
  pageText,
  sortedBy,
  type FleetCounts,
  type FleetModel,
  type FleetRow,
  type FleetSort,
  type RowsPage,
  type RowsQuery,
} from '@/lib/fleet';
import { PROBLEM_STATES, pauseLine, pauseOf, stateWord } from '@/lib/glossary';
import { macModels, offlineFor } from '@/lib/my-macs';
import { money, shortModel } from './shared';

/** Now ¢/h, as the hero writes it ("1.90¢/h"). */
export const nowCents = (usdPerHour: number | null | undefined) =>
  usdPerHour == null || !Number.isFinite(usdPerHour)
    ? '—'
    : paceCents(usdPerHour);

const COLUMNS: { sort: FleetSort; label: string }[] = [
  { sort: 'name', label: 'Mac' },
  { sort: 'state', label: 'State' },
  { sort: 'chip', label: 'Chip' },
  { sort: 'now', label: 'Now' },
  { sort: 'pay', label: 'Inference' },
];
const SORT_OPTIONS: { sort: FleetSort; label: string }[] = [
  { sort: 'attention', label: 'Needs attention first' },
  ...COLUMNS.map((c) => ({ sort: c.sort, label: c.label })),
];

/** Who holds a connected row's Darkbloom on purpose (it is Stopped to every other Mac): its
 * chip says "Paused for power", and it is no problem. */
const heldBy = (row: FleetRow) =>
  row.status === 'connected' && row.state === 'Stopped'
    ? pauseOf(row.pause)
    : null;

/** The word a row's state chip says: the Mac's state, else why it has none. */
export function rowState(row: FleetRow, live: boolean): string {
  if (row.status === 'connected' && !live) return 'Last readings';
  if (row.status === 'stale' && row.at != null)
    return `Offline ${offlineFor(row.at)}`;
  const by = heldBy(row);
  if (by) return pauseLine(by);
  return row.state ? stateWord(row.state) : (STATUS_WORDS[row.status] ?? '');
}

/** The table for a fleet too big for one card per Mac (native/machines.py `rows`): the Macs
 * counted by state, a search and two filters, and one page of rows, the ones that need a look
 * first. A row opens that Mac's own dashboard. */
export function FleetTable({
  counts,
  chips,
  models,
  page,
  query,
  onQuery,
  range,
  live,
  canManage,
  saving,
  onRemove,
}: {
  counts: FleetCounts;
  chips: { label: string; count: number }[];
  models: FleetModel[];
  page: RowsPage | null;
  query: RowsQuery;
  onQuery: (query: RowsQuery) => void;
  range: string;
  live: boolean;
  canManage: boolean;
  saving: boolean;
  onRemove: (installation: string) => void;
}) {
  const [text, setText] = useState(query.q);
  // Typing waits a moment before it asks the Mac for a new page.
  useEffect(() => {
    if (text.trim() === query.q.trim()) return;
    const timer = setTimeout(
      () => onQuery({ ...query, q: text, offset: 0 }),
      300,
    );
    return () => clearTimeout(timer);
  }, [text, query, onQuery]);
  const dir = query.dir ?? defaultDir(query.sort);
  const rows = page?.rows ?? [];
  const matched = page?.matched ?? 0;
  const offset = page?.offset ?? query.offset;
  const options = (
    values: { value: string; label: string }[],
    current: string,
  ) =>
    current && !values.some((v) => v.value === current)
      ? [...values, { value: current, label: current }]
      : values;
  return (
    <section className="panel fleet-table" aria-label="Your Macs">
      <div className="fleet-strip" role="group" aria-label="Show Macs by state">
        {GROUPS.map((group) => (
          <button
            key={group}
            type="button"
            className="fleet-chip"
            data-group={group}
            aria-pressed={query.state === group}
            onClick={() =>
              onQuery({
                ...query,
                state: query.state === group ? '' : group,
                offset: 0,
              })
            }
          >
            {GROUP_LABEL[group]} <b>{counts[group]}</b>
          </button>
        ))}
      </div>
      <div className="fleet-filters">
        <input
          type="search"
          value={text}
          maxLength={48}
          placeholder="Search Macs"
          aria-label="Search Macs"
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => setText(e.target.value)}
        />
        <select
          aria-label="Chip"
          value={query.chip}
          onChange={(e) =>
            onQuery({ ...query, chip: e.target.value, offset: 0 })
          }
        >
          <option value="">All chips</option>
          {options(
            chips.map((c) => ({
              value: c.label,
              label: `${c.label} (${c.count})`,
            })),
            query.chip,
          ).map((c) => (
            <option key={c.value} value={c.value}>
              {c.label}
            </option>
          ))}
        </select>
        <select
          aria-label="Model"
          value={query.model}
          onChange={(e) =>
            onQuery({ ...query, model: e.target.value, offset: 0 })
          }
        >
          <option value="">All models</option>
          {options(
            models.map((m) => ({
              value: m.model,
              label: `${shortModel(m.model)} (${m.count ?? m.macs.length})`,
            })),
            query.model,
          ).map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
        <select
          className="fleet-sort"
          aria-label="Sort by"
          value={query.sort}
          onChange={(e) =>
            onQuery({
              ...query,
              sort: e.target.value as FleetSort,
              dir: undefined,
              offset: 0,
            })
          }
        >
          {SORT_OPTIONS.map((o) => (
            <option key={o.sort} value={o.sort}>
              {o.label}
            </option>
          ))}
        </select>
        {filtered(query) && (
          <button
            type="button"
            className="text-link"
            onClick={() => {
              setText('');
              onQuery({ ...NO_QUERY, sort: query.sort, dir: query.dir });
            }}
          >
            Clear
          </button>
        )}
      </div>
      <div className="fleet-grid" role="table" aria-label="Macs">
        <div role="row" className="fleet-head">
          {COLUMNS.slice(0, 2).map((c) => (
            <HeadCell key={c.sort} {...{ c, query, dir, onQuery }} />
          ))}
          <span role="columnheader" className="fleet-models">
            Models
          </span>
          {COLUMNS.slice(2).map((c) => (
            <HeadCell
              key={c.sort}
              {...{ c, query, dir, onQuery }}
              label={c.sort === 'pay' ? `Inference · ${range}` : c.label}
            />
          ))}
          <span role="columnheader" aria-hidden="true" />
        </div>
        {rows.map((row) => {
          const word = row.state;
          const serving = live && word === 'Serving';
          const problem =
            word != null &&
            !heldBy(row) &&
            PROBLEM_STATES.includes(word as never);
          const connected = live && row.status === 'connected';
          return (
            <div role="row" key={row.installation} className="fleet-row">
              <span role="cell" className="fleet-name">
                {row.local || row.status === 'identity-changed' ? (
                  <strong>{row.name}</strong>
                ) : (
                  <a
                    className="text-link"
                    href={`${row.url}/?screen=overview`}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={`Open ${row.name}`}
                  >
                    {row.name} <ArrowUpRight size={13} aria-hidden="true" />
                  </a>
                )}
                {row.local && <small> This Mac</small>}
              </span>
              <span role="cell" className="fleet-state">
                <span
                  className={`mac-status ${serving ? 'is-ready' : ''}`}
                  data-tone={problem ? 'attention' : undefined}
                >
                  {rowState(row, live)}
                </span>
              </span>
              <span role="cell" className="fleet-models">
                {macModels(row.models, row.modelCount, shortModel)}
              </span>
              <span role="cell" className="fleet-chipname">
                {row.class}
              </span>
              <span role="cell" className="fleet-now">
                {nowCents(connected ? row.ratePerHour : null)}
                <small>/h</small>
              </span>
              <span role="cell" className="fleet-pay">
                {money(row.knownInferenceUsd)}
              </span>
              <span role="cell" className="fleet-act">
                {canManage && !row.local && (
                  <button
                    type="button"
                    className="text-link muted"
                    disabled={saving}
                    onClick={() => onRemove(row.installation)}
                  >
                    Remove
                  </button>
                )}
              </span>
            </div>
          );
        })}
      </div>
      {!page && <p className="footnote">Loading your Macs…</p>}
      {page && !rows.length && (
        <p className="footnote">
          {filtered(query) ? 'No Macs match.' : 'No Macs yet.'}
        </p>
      )}
      <div className="fleet-pager">
        <span>{page ? pageText(offset, rows.length, matched) : ''}</span>
        <Button
          type="button"
          variant="outline"
          disabled={offset <= 0}
          onClick={() =>
            onQuery({
              ...query,
              offset: Math.max(0, offset - (page?.limit ?? 25)),
            })
          }
        >
          Previous
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={!page || offset + rows.length >= matched}
          onClick={() =>
            onQuery({ ...query, offset: offset + (page?.limit ?? 25) })
          }
        >
          Next
        </Button>
      </div>
    </section>
  );
}

function HeadCell({
  c,
  label,
  query,
  dir,
  onQuery,
}: {
  c: { sort: FleetSort; label: string };
  label?: string;
  query: RowsQuery;
  dir: 'asc' | 'desc';
  onQuery: (query: RowsQuery) => void;
}) {
  const on = query.sort === c.sort;
  return (
    <span
      role="columnheader"
      aria-sort={on ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}
      className={`fleet-col-${c.sort}`}
    >
      <button type="button" onClick={() => onQuery(sortedBy(query, c.sort))}>
        {label ?? c.label}
        {on ? (dir === 'asc' ? ' ↑' : ' ↓') : ''}
      </button>
    </span>
  );
}
