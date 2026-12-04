'use client';
import { recordSupportIssue } from '@/lib/support-issues';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Laptop, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { money, RangePicker, shortModel } from './shared';
import { ActionRow, FoldRow, NavRow, StdCard, StdRows } from './std-rows';
import { rememberModelNames } from '@/lib/model-label';
import {
  CARDS,
  NO_QUERY,
  STATUS_WORDS,
  demandLabel,
  rowsPath,
  validCounts,
  validFleetModels,
  validRows,
  type FleetCounts,
  type FleetModel,
  type RowsPage,
  type RowsQuery,
} from '@/lib/fleet';
import { PROBLEM_STATES, pauseLine, stateWord } from '@/lib/glossary';
import {
  fleetPaceWindow,
  macMode,
  macModels,
  macPaceWindow,
  macState,
  macsCount,
  offlineFor,
  pausedBy,
} from '@/lib/my-macs';
import { AddAnotherMacSheet } from './add-another-mac';
import { FleetTable, nowCents } from './fleet-table';
import { FindMacs } from './find-macs';
import { addAnotherMacText } from '@/lib/add-another-mac';
import { onRefreshRequest } from '@/lib/refresh-signal';
import { isPeerOrigin } from '@/lib/phone-access';
import { formatTemperature, temperatureIn } from '@/lib/temperature';
import { useTemperatureUnit } from './temperature-setting';

type Summary = {
  at: number | null;
  from: number;
  to: number;
  name: string;
  chip: string;
  memoryGB: number | null;
  models: string[];
  modelCount?: number;
  strategy?: string | null;
  ready: boolean;
  switching: boolean;
  optimizer: string;
  cpuPercent: number | null;
  gpuPercent: number | null;
  cpuTempF: number | null;
  gpuTempF: number | null;
  ratePerHour: number | null;
  /** The window ratePerHour covers (seconds); an older peer sends none (5 minutes). */
  rateWindowSeconds?: number | null;
  knownInferenceUsd: number | null;
  earningsFresh: boolean;
  coveredSeconds: number;
  coverageSeconds: number;
  /** Beta 56: paid jobs in the last 10 min and why it isn't serving (lib/my-macs macState). */
  recentPaidJobs?: number | null;
  reason?: string | null;
};
type Mac = {
  installation: string;
  name: string;
  local: boolean;
  url: string | null;
  status:
    | 'connected'
    | 'connecting'
    | 'stale'
    | 'unreachable'
    | 'identity-changed'
    | 'duplicate-device';
  included: boolean;
  report: Summary | null;
};
type Fleet = {
  at: number;
  hours: number;
  canManage: boolean;
  limit: number;
  machines: Mac[];
  knownInferenceUsd: number | null;
  included: number;
  complete: boolean;
  managedRemoteAvailable: false;
  ratePerHour: number | null;
  rateMacs: number;
  /** The windows the reporting Macs' paces cover (seconds). */
  rateWindows?: number[];
  models: FleetModel[];
  /** Asked with view=summary (native/machines.py `summary`). A fleet of more than CARDS Macs
   * comes as `table`: no rows here, only the counts; its rows come a page at a time. */
  table?: boolean;
  total?: number;
  localName?: string;
  counts?: FleetCounts;
  chips?: { label: string; count: number }[];
  modelCount?: number;
};
const percent = (n: number | null) => (n == null ? '—' : `${Math.round(n)}%`);
const statuses = STATUS_WORDS;
function valid(v: unknown): v is Fleet {
  const d = v as Fleet;
  return (
    !!d &&
    Number.isFinite(d.at) &&
    [1, 24, 168].includes(d.hours) &&
    typeof d.canManage === 'boolean' &&
    Number.isInteger(d.limit) &&
    d.limit >= 10 &&
    d.limit <= 1000 &&
    Array.isArray(d.machines) &&
    (d.table === true
      ? d.machines.length === 0 &&
        validCounts(d.counts) &&
        Number.isInteger(d.total) &&
        (d.total as number) > CARDS &&
        (d.total as number) <= d.limit &&
        Array.isArray(d.chips)
      : d.machines.length > 0) &&
    d.machines.length <= d.limit &&
    (d.ratePerHour === null || Number.isFinite(d.ratePerHour)) &&
    Number.isInteger(d.rateMacs) &&
    validFleetModels(d.models) &&
    d.machines.every(
      (m) =>
        typeof m.name === 'string' &&
        /^[a-f0-9]{32}$/.test(m.installation) &&
        m.status in statuses &&
        typeof m.local === 'boolean' &&
        (m.local || isPeerOrigin(m.url)) &&
        (m.report === null ||
          (Array.isArray(m.report.models) &&
            m.report.models.every((x) => typeof x === 'string') &&
            typeof m.report.coverageSeconds === 'number')),
    )
  );
}

/** More Macs: "Add another Mac" as an action row, one outline button (1.62 polish), above the
 * Connect a Mac row that folds the Tailscale steps. */
function AddAnotherMacRow() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <ActionRow
        label={addAnotherMacText.button}
        line={addAnotherMacText.moreDetail}
        action={addAnotherMacText.rowAction}
        onAction={() => setOpen(true)}
      />
      <AddAnotherMacSheet open={open} onOpenChange={setOpen} />
    </>
  );
}

export function MyMacs({ paused = false }: { paused?: boolean }) {
  const active = useScreenActive(),
    { navigate } = useAppNavigation(),
    unit = useTemperatureUnit();
  const [hours, setHours] = useState(24),
    [data, setData] = useState<Fleet | null>(null),
    [rows, setRows] = useState<RowsPage | null>(null),
    [query, setQuery] = useState<RowsQuery>(NO_QUERY),
    [error, setError] = useState('');
  const [name, setName] = useState(''),
    [url, setUrl] = useState(''),
    [ownName, setOwnName] = useState('');
  const [message, setMessage] = useState(''),
    [saveError, setSaveError] = useState(''),
    [saving, setSaving] = useState(false);
  const version = useRef(0),
    pending = useRef(false),
    // The table's page and query are read when a poll runs, not when its callback was made.
    queryRef = useRef<RowsQuery>(NO_QUERY),
    tableRef = useRef(false),
    lastPoll = useRef(0);
  // True when this read landed, false when it failed, null when a newer read replaced it.
  const refresh = useCallback(
    async (signal?: AbortSignal): Promise<boolean | null> => {
      const own = ++version.current;
      try {
        const timeout = () =>
          signal
            ? AbortSignal.any([signal, AbortSignal.timeout(10000)])
            : AbortSignal.timeout(10000);
        const get = async (path: string): Promise<unknown> => {
          const response = await fetch(path, {
            cache: 'no-store',
            signal: timeout(),
          });
          if (!response.ok)
            throw Error(
              'Could not refresh your Macs. Keep the dashboard Mac awake and connected.',
            );
          return response.json();
        };
        // A fleet shown as a table also asks for its page of rows; once it is known to be one,
        // the two requests go together.
        const rowsAt = () => rowsPath(hours, queryRef.current);
        const summaryAt = `/api/machines?hours=${hours}&view=summary`;
        let value: unknown, page: unknown;
        if (tableRef.current) {
          [value, page] = await Promise.all([get(summaryAt), get(rowsAt())]);
        } else {
          value = await get(summaryAt);
          if ((value as Fleet | null)?.table === true)
            page = await get(rowsAt());
        }
        if (!valid(value) || value.hours !== hours)
          throw Error(
            'Could not read this fleet response. Update BloomGauge on each Mac.',
          );
        let rowsPage: RowsPage | null = null;
        if (value.table) {
          if (!validRows(page, hours, isPeerOrigin))
            throw Error(
              'Could not read this fleet response. Update BloomGauge on each Mac.',
            );
          rowsPage = page;
        }
        if (own !== version.current) return null;
        tableRef.current = value.table === true;
        // Catalog names for every Mac's models (lib/model-label.ts), before they paint.
        for (const names of [
          (value as { names?: unknown }).names,
          rowsPage?.names,
        ])
          rememberModelNames(
            names && typeof names === 'object' && !Array.isArray(names)
              ? (names as Record<string, unknown>)
              : null,
          );
        setData(value);
        setRows(rowsPage);
        setError('');
        return true;
      } catch (e) {
        if (own !== version.current || signal?.aborted) return null;
        setError(
          e instanceof Error ? e.message : 'Macs are temporarily unavailable.',
        );
        return false;
      }
    },
    [hours],
  );
  useEffect(() => {
    if (!active || paused) return;
    const controller = new AbortController();
    let alive = true,
      busy = false;
    async function poll() {
      if (busy || document.visibilityState !== 'visible') return;
      // A table's two requests are small, but the Macs behind it are read once a minute or so.
      if (tableRef.current && Date.now() - lastPoll.current < 9000) return;
      lastPoll.current = Date.now();
      busy = true;
      try {
        await refresh(controller.signal);
      } finally {
        busy = false;
      }
    }
    void poll();
    const timer = setInterval(() => {
      if (alive) void poll();
    }, 5000);
    const visible = () => {
      if (document.visibilityState === 'visible') void poll();
    };
    document.addEventListener('visibilitychange', visible);
    // Pull to refresh: read now, even if a poll is waiting on a slow answer.
    const unsubscribe = onRefreshRequest(() => refresh(controller.signal));
    return () => {
      unsubscribe();
      alive = false;
      controller.abort();
      version.current++;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [active, paused, refresh]);
  async function save(body: Record<string, string>) {
    if (pending.current) return;
    pending.current = true;
    setSaving(true);
    setMessage('');
    setSaveError('');
    try {
      const response = await fetch('/api/machines', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'machines',
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(12000),
      });
      const value = (await response.json()) as {
        saved?: boolean;
        error?: string;
      };
      if (!response.ok || value.saved !== true)
        throw Error(
          typeof value.error === 'string'
            ? value.error
            : 'Could not save this Mac connection.',
        );
      if (body.action === 'add') {
        setName('');
        setUrl('');
      }
      setMessage(
        body.action === 'remove'
          ? 'Mac removed from this dashboard. It keeps running independently.'
          : body.action === 'rename'
            ? 'Mac name saved.'
            : 'Mac connected. Its first readings will appear shortly.',
      );
      await refresh();
    } catch (e) {
      recordSupportIssue('action', 'overview');
      setSaveError(
        e instanceof Error
          ? e.message
          : 'Could not save this connection. Refresh before retrying.',
      );
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }
  // The table asks for another page, sort or filter: read it now, not at the next poll.
  const changeQuery = useCallback(
    (next: RowsQuery) => {
      queryRef.current = next;
      setQuery(next);
      void refresh();
    },
    [refresh],
  );
  const current = data?.hours === hours ? data : null;
  const live = !!current && !error && !paused;
  // Macs in the fleet, and those serving: counted by the Mac for a table, from the cards otherwise.
  const total = current?.table
    ? (current.total ?? 0)
    : (current?.machines.length ?? 0);
  const ready = current?.table
    ? (current.counts?.serving ?? 0)
    : current?.machines.filter(
        (m) => macState(m.status, m.report) === 'Serving',
      ).length || 0;
  const localName =
    current?.machines.find((m) => m.local)?.name ?? current?.localName;
  const range =
    hours === 1
      ? 'last hour'
      : hours === 24
        ? 'last 24 hours'
        : 'last 7 × 24 h';
  return (
    <section className="my-macs" aria-label="All Macs">
      {/* 1.62 polish: no slogan hero; the standard period picker, for every card here. */}
      <div className="my-macs-bar">
        <RangePicker
          label="Earnings window"
          presets={['1h', '24h', '7d']}
          value={{ preset: hours === 168 ? '7d' : `${hours}h` }}
          onChange={({ preset }) => {
            setHours(preset === '7d' ? 168 : preset === '1h' ? 1 : 24);
            setData(null);
          }}
        />
      </div>
      {error && (
        <div className="notice" role="alert">
          {error}{' '}
          <button className="text-link" onClick={() => void refresh()}>
            Retry
          </button>
        </div>
      )}
      {paused && (
        <div className="notice">
          View paused. Each Mac keeps collecting and running its Manager.
        </div>
      )}
      {/* Combined stats only when there is something to combine: one Mac's card says it all.
          1.62 polish: one card of stats (spec §3); how they're counted is its ⓘ. */}
      {total !== 1 && (
        <StdCard
          title="Your Macs combined"
          className="mac-summary"
          info="Only the inference credits each Mac earned count: balances and base rewards are left out, so nothing counts twice. Stale, offline or duplicate Macs are left out of the total."
        >
          <div className="mac-stats">
            <div className="mac-stat">
              <span className="mac-stat-label">Earning now</span>
              <strong className="mac-total">
                {nowCents(live ? (current?.ratePerHour ?? null) : null)}
                <small>/h</small>
              </strong>
              <p>
                {current
                  ? macsCount(current.rateMacs, total, 'reporting')
                  : 'Loading your Macs…'}{' '}
                · {fleetPaceWindow(current?.rateWindows)}
              </p>
            </div>
            <div className="mac-stat">
              <span className="mac-stat-label">Inference · {range}</span>
              <strong className="mac-total">
                {money(current?.knownInferenceUsd ?? null)}
              </strong>
              <p>
                {current
                  ? macsCount(current.included, total, 'included')
                  : 'Loading your Macs…'}
                {current && !current.complete ? ' · partial coverage' : ''}
                {!live && current ? ' · last readings' : ''}
              </p>
            </div>
            <div className="mac-stat">
              <span className="mac-stat-label">Serving</span>
              <strong className="mac-total">
                {current ? ready : '—'}
                <small> / {current ? total : '—'}</small>
              </strong>
              {!live && (
                <p>
                  {paused ? 'Paused display.' : 'Waiting for current readings.'}
                </p>
              )}
            </div>
          </div>
        </StdCard>
      )}
      {/* Only with two models or more: one row repeats the combined card (phone P2-7). */}
      {current && (current.modelCount ?? current.models.length) > 1 && (
        <StdCard
          title="Models across your Macs"
          className="mac-models-panel"
          info="Earning now is each live Mac’s confirmed pay over its last 30 warm minutes (5 on an older BloomGauge, which adds nothing here when it serves two models), split by what each model earned. Load is the network’s requests per Mac serving that model now; ×usual compares it with its usual for this time of day."
        >
          <div className="mac-models-table" role="table">
            <div role="row" className="mac-models-head">
              <span role="columnheader">Model</span>
              <span role="columnheader">Serving on</span>
              <span role="columnheader">Earning now</span>
              <span role="columnheader">Load</span>
            </div>
            {current.models.map((m) => {
              const d = demandLabel(m.demand);
              const names = m.macs.map(
                (id) =>
                  current.machines.find((x) => x.installation === id)?.name ??
                  'Mac',
              );
              // A table's rollup names no Macs (too many): it counts them.
              const count = m.count ?? m.macs.length;
              return (
                <div role="row" key={m.model}>
                  <span role="cell" className="mac-model-name">
                    {shortModel(m.model)}
                  </span>
                  <span role="cell">
                    {names.length
                      ? names.join(', ')
                      : `${count} ${count === 1 ? 'Mac' : 'Macs'}`}
                  </span>
                  <span role="cell">
                    {nowCents(live ? m.ratePerHour : null)}
                    <small>/h</small>
                  </span>
                  <span role="cell" className={`mac-demand is-${d.tone}`}>
                    {d.text}
                  </span>
                </div>
              );
            })}
          </div>
          {(current.modelCount ?? 0) > current.models.length && (
            <p className="footnote">
              The {current.models.length} most served of {current.modelCount}{' '}
              models.
            </p>
          )}
        </StdCard>
      )}
      {current?.table && (
        <FleetTable
          counts={current.counts as FleetCounts}
          chips={current.chips ?? []}
          models={current.models}
          page={rows}
          query={query}
          onQuery={changeQuery}
          range={range}
          live={live}
          canManage={current.canManage}
          saving={saving}
          onRemove={(installation) =>
            void save({ action: 'remove', installation })
          }
        />
      )}
      <div className="mac-cards">
        {current?.machines.map((mac) => {
          const r = mac.report,
            connected = live && mac.status === 'connected';
          // Held on purpose (Pause on battery, Pause now, an add-on): "Paused for power", calm.
          const by = connected ? pausedBy(mac.status, r) : null;
          const state = by
            ? pauseLine(by)
            : connected
              ? stateWord(macState(mac.status, r) ?? statuses.connected)
              : !live && mac.status === 'connected'
                ? 'Last readings'
                : mac.status === 'stale' && r?.at != null
                  ? `Offline ${offlineFor(r.at)}`
                  : statuses[mac.status];
          const coverage = r
            ? Math.min(
                100,
                Math.max(0, (100 * r.coveredSeconds) / r.coverageSeconds),
              )
            : 0;
          // Green only while it serves (spec §2.7): an Idle Mac is a neutral card and chip; a
          // problem state's dot is amber.
          const word = live ? macState(mac.status, r) : null;
          const serving = connected && word === 'Serving';
          const problem = word != null && !by && PROBLEM_STATES.includes(word);
          return (
            <article
              key={mac.installation}
              className={`panel mac-card ${serving ? 'is-ready' : ''}`}
              aria-label={mac.name}
            >
              <header>
                <Laptop size={23} />
                <div>
                  <h2>{mac.name}</h2>
                  <span>
                    {mac.local ? 'This Mac · ' : ''}
                    {r?.chip || 'Apple Silicon'}
                    {r?.memoryGB ? ` · ${r.memoryGB} GB` : ''}
                  </span>
                </div>
              </header>
              <span
                className={`mac-status ${serving ? 'is-ready' : ''}`}
                data-tone={problem ? 'attention' : undefined}
              >
                {state}
              </span>
              <p className="mac-models">
                {macModels(r?.models ?? [], r?.modelCount, shortModel)}
              </p>
              {r?.models.length === 1 &&
                (() => {
                  const d = demandLabel(
                    current.models.find((m) => m.model === r.models[0])
                      ?.demand ?? null,
                  );
                  return (
                    d.tone !== 'unknown' && (
                      <span className={`mac-demand is-${d.tone}`}>
                        {d.text}
                      </span>
                    )
                  );
                })()}
              <div className="mac-metrics">
                <div>
                  <span>Inference · {range}</span>
                  <strong>{money(r?.knownInferenceUsd ?? null)}</strong>
                </div>
                <div>
                  <span>
                    Now
                    {r ? ` · ${macPaceWindow(r.rateWindowSeconds)}` : ''}
                  </span>
                  <strong>
                    {nowCents(connected ? (r?.ratePerHour ?? null) : null)}
                    <small>/h</small>
                  </strong>
                </div>
              </div>
              <FoldRow
                className="mac-details"
                label="Hardware, coverage & freshness"
              >
                <div className="mac-coverage">
                  <div>
                    <span>Settled coverage</span>
                    <span>{r ? `${Math.round(coverage)}%` : 'Unknown'}</span>
                  </div>
                  <progress
                    value={coverage}
                    max={100}
                    aria-label={`${mac.name} earnings coverage`}
                  />
                </div>
                {r && (
                  <>
                    <div className="mac-hardware">
                      <span>
                        CPU <b>{percent(connected ? r.cpuPercent : null)}</b>
                      </span>
                      <span>
                        GPU <b>{percent(connected ? r.gpuPercent : null)}</b>
                      </span>
                      <span>
                        GPU{' '}
                        <b>
                          {formatTemperature(
                            connected
                              ? temperatureIn(r.gpuTempF, 'F', unit)
                              : null,
                            unit,
                          )}
                        </b>
                      </span>
                    </div>
                  </>
                )}
                {r?.at != null && (
                  <p className="footnote">
                    Last reading {new Date(r.at * 1000).toLocaleString()}
                  </p>
                )}
              </FoldRow>
              <p className="footnote">
                {r ? macMode(r.optimizer, r.strategy) : 'Awaiting readings'}
                {r && !r.earningsFresh ? ' · earnings need a fresh sync' : ''}
              </p>
              {mac.status === 'identity-changed' && (
                <p className="notice">
                  This address now identifies a different installation.
                  Reconnect it on the dashboard host Mac.
                </p>
              )}
              {mac.status === 'unreachable' && (
                <p className="footnote">
                  Check that this Mac is awake, BloomGauge is running and
                  Tailscale is connected.{' '}
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => void refresh()}
                  >
                    Retry
                  </button>
                </p>
              )}
              {mac.status === 'duplicate-device' && (
                <p className="footnote">
                  Another installation is reporting the same physical device. It
                  is counted once.
                </p>
              )}
              {/* This Mac is the app you're in: no link to itself, and no empty footer
                  (1.62 polish). Another Mac opens in a new tab: ↗. */}
              {!mac.local && (
                <footer>
                  {mac.status === 'identity-changed' ? (
                    <span className="footnote">Reconnect before opening</span>
                  ) : (
                    <a
                      className="text-link"
                      href={`${mac.url}/?screen=overview`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open {mac.name}{' '}
                      <ArrowUpRight size={14} aria-hidden="true" />
                    </a>
                  )}
                  {current.canManage && (
                    <button
                      className="text-link muted"
                      disabled={saving}
                      onClick={() =>
                        void save({
                          action: 'remove',
                          installation: mac.installation,
                        })
                      }
                    >
                      Remove
                    </button>
                  )}
                </footer>
              )}
            </article>
          );
        })}
      </div>
      {(current?.table || current?.machines.some((m) => !m.local)) && (
        <p className="footnote">Open a Mac for its own charts and controls.</p>
      )}
      {/* 1.62 polish: one card for more Macs. Add another Mac sends the download link; the
          Tailscale steps and the forms fold under one Connect a Mac row (spec). */}
      <StdCard title="More Macs" className="mac-connections">
        <StdRows>
          <AddAnotherMacRow />
          {current?.canManage && (
            <FindMacs
              room={current.limit - total}
              onAdded={() => void refresh()}
            />
          )}
          {current?.canManage && (
            <FoldRow
              className="mac-connect"
              label="Connect a Mac"
              line={`Show your other Macs here, up to ${current.limit}. Each keeps its own Manager.`}
            >
              <ol className="mac-setup-steps">
                <li>
                  <strong>Install BloomGauge on each Mac</strong> and finish its
                  setup.
                </li>
                <li>
                  <strong>Install Tailscale on every Mac</strong>, signed in to
                  the same account. Being on the same Wi-Fi isn’t enough:
                  BloomGauge only reaches your other Macs through Tailscale.
                </li>
                <li>
                  <strong>On the other Mac</strong>, open More → Settings →
                  Phone access, choose Enable phone access and copy its private
                  address (it ends in <code>.ts.net</code> and its port, such as{' '}
                  <code>.ts.net:8443</code>).
                </li>
                <li>
                  <strong>Here</strong>, give that Mac a name and paste the
                  address. Repeat for each Mac.
                </li>
              </ol>
              <p>
                Connections are read-only and private to your Tailscale account.
                Nothing goes through a BloomGauge server, and it’s free.
              </p>
              <form
                className="mac-rename"
                onSubmit={(e) => {
                  e.preventDefault();
                  void save({ action: 'rename', name: ownName });
                }}
              >
                <label>
                  Name this dashboard Mac
                  <input
                    value={ownName}
                    placeholder={localName || 'This Mac'}
                    maxLength={48}
                    onChange={(e) => setOwnName(e.target.value)}
                    autoComplete="off"
                  />
                </label>
                <Button
                  type="submit"
                  variant="outline"
                  disabled={saving || !ownName.trim()}
                >
                  Save name
                </Button>
              </form>
              {total < current.limit ? (
                <form
                  className="mac-add-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void save({ action: 'add', name, url });
                  }}
                >
                  <label>
                    Other Mac’s name
                    <input
                      value={name}
                      maxLength={48}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Studio Mac"
                      autoComplete="off"
                    />
                  </label>
                  <label>
                    Its Phone access address
                    <input
                      type="url"
                      value={url}
                      onChange={(e) => setUrl(e.target.value)}
                      maxLength={220}
                      placeholder="Paste the private HTTPS address"
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </label>
                  <button
                    className="setup-primary"
                    disabled={saving || !name.trim() || !url.trim()}
                  >
                    {saving ? (
                      <>
                        <RefreshCw size={15} />
                        Checking…
                      </>
                    ) : (
                      'Connect Mac'
                    )}
                  </button>
                </form>
              ) : (
                <p>
                  All {current.limit} Mac slots are in use. Remove a connection
                  to add another.
                </p>
              )}
              <StdRows>
                <NavRow
                  label="Phone access setup"
                  line="In Settings, on this Mac."
                  onClick={() => navigate('settings#phone')}
                />
              </StdRows>
            </FoldRow>
          )}
        </StdRows>
        {current && !current.canManage && (
          <p className="mac-connect-note">
            Add, rename or remove connections in BloomGauge on the dashboard
            host Mac. Your phone can monitor the whole group from this page.
          </p>
        )}
        {message && (
          <p className="notice" role="status">
            {message}
          </p>
        )}
        {saveError && (
          <p className="notice" role="alert">
            {saveError}
          </p>
        )}
      </StdCard>
    </section>
  );
}
