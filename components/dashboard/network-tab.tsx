'use client';
// Analysis › Network: Demand and Network in one tab, laid out like Darkbloom's console
// (Andrew, Oct 19: "'demand' and 'network' should be the same tab ... very similar to how
// darkbloom's console works"). Redesign pass 2 (spec §4): the network only, about half as long.
// The network now, where the work is, demand over time (activity by model folded under it), a
// typical day, the busiest hours, what each model pays, Network news, then Top accounts and the
// fleet folded. This Mac's rows left: When it pays you for Models, Is demand reaching your Mac?
// for Activity, Decision details for Diagnostics, Demand watch for Settings › Notifications.
// Rendered by the Models tab (optimizer-tab.tsx), which owns Network news's model names.
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { AppScreen, useScreenActive } from './app-navigation';
import { startChartPolling } from '@/lib/chart-polling';
import { sanitizeNetworkResponse } from '@/lib/network-response';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';
import { age, money, num, shortModel } from './shared';
import { ModelDemandPanel, type Capacity } from './model-demand';
import { directoryRows } from '@/lib/provider-directory';
import { TopAccounts } from './top-accounts';
import { NetworkContributionsPanel } from './network-contributions';
import { NetworkDemandPanel } from './network-demand';
import { NetworkVolumePanel } from './network-volume';
import { WeeklyTraffic } from './network-weekly';
import {
  DemandDay,
  ModelPrices,
  ModelsNow,
  useNextHour,
} from './analysis-demand';
import {
  networkLabels,
  readNetworkBoard,
  shortCount,
  type ModelPrice,
  type NetworkBoard,
} from '@/lib/network-board';
import { distinctLabels } from '@/lib/model-label';
import { FoldCard, LazyFold } from './lazy-fold';
import { LinkRow, StdCard, StdRows } from './std-rows';
type Geo = {
  key: string;
  city?: string;
  region?: string;
  country?: string;
  requests?: number;
  providers?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  gpu_cores?: number;
};
type Provider = {
  machine_model?: string;
  cpu_cores?: { total: number };
  memory_bandwidth_gbs?: number;
  decode_tps?: number;
  requests_served?: number;
  tokens_generated?: number;
  current_model?: string;
  id: string;
  chip?: string;
  hardware_chip?: string;
  gpu_cores?: number;
  memory_gb?: number;
  models?: string[];
  trust_level?: string;
  status?: string;
  routable?: boolean;
};
type Stats = {
  active_providers?: number;
  total_gpu_cores?: number;
  total_cpu_cores?: number;
  total_memory_gb?: number;
  total_bandwidth_gbs?: number;
  network_capacity_tps?: number;
  active_power_watts?: number;
  location_window_hours?: number;
  request_regions?: Geo[];
  request_locations?: Geo[];
  provider_regions?: Geo[];
  provider_locations?: Geo[];
  unknown_request_location_requests?: number;
  unknown_location_providers?: number;
  request_flows?: { key: string; from: Geo; to: Geo; requests: number }[];
  providers?: Provider[];
  network_utilization?: {
    utilization?: number;
    warm_utilization?: number;
    token_budget_utilization?: number;
    bottleneck_model?: string;
  };
};
type Source<T> = {
  status: string;
  updatedAt?: number;
  error?: string;
  data?: T;
};
type NetworkState = {
  totals?: Source<{
    jobs: number;
    tokens: number;
    earnings_micro_usd: number;
    reward_earnings_micro_usd: number;
    work_earnings_micro_usd: number;
    active_accounts: number;
  }>;
  capacity?: Source<{ models: Capacity[] }>;
  stats?: Source<Stats>;
  backfill?: Source<{ windows: string[] }>;
  series?: Source<unknown>;
};
/** Places shown in Request origins and Provider locations until "Show all". */
const PLACES = 20;
function location(g: Geo) {
  return (
    [g.city, g.region, g.country].filter(Boolean).join(', ') ||
    g.key ||
    'Unknown'
  );
}
/** The network's day and every model's price: one small read a minute. */
function useNetworkBoard(enabled: boolean, paused: boolean) {
  const [board, setBoard] = useState<NetworkBoard | null>(null),
    [error, setError] = useState('');
  useEffect(() => {
    if (!enabled || (paused && board)) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch('/api/network/board', {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('Prices could not be refreshed. Retrying.');
        const value = readNetworkBoard(await res.json());
        if (!value) throw Error('Prices returned incomplete data. Retrying.');
        return value;
      },
      onValue: (value) => {
        setBoard(value);
        setError('');
      },
      onError: (e) => setError(e.message),
      intervalMs: 60000,
      repeat: !paused,
    });
  }, [enabled, paused]);
  return { board, error };
}

const hoursText = (seconds: number) =>
  seconds >= 23.5 * 3600
    ? '24 h'
    : `last ${Math.max(1, Math.round(seconds / 3600))} h`;

export function NetworkView({
  paused,
  model,
  serving,
  hosting,
  news,
}: {
  paused: boolean;
  /** The Model menu's pick ('' for all models), for the last 24 hours chart. */
  model: string;
  /** The model this Mac serves. */
  serving: string | null;
  /** Every model this Mac hosts (null until read), for Demand over time's default lines. */
  hosting: string[] | null;
  /** Network news (network-news.tsx), with this Mac's model names. */
  news: ReactNode;
}) {
  return (
    <AppScreen name="network">
      <NetworkScreen
        paused={paused}
        model={model}
        serving={serving}
        hosting={hosting}
        news={news}
      />
    </AppScreen>
  );
}

function NetworkScreen({
  paused,
  model,
  serving,
  hosting,
  news,
}: Parameters<typeof NetworkView>[0]) {
  const screenActive = useScreenActive();
  const pageVisible = usePageVisible();
  const [data, setData] = useState<NetworkState | null>(null),
    [error, setError] = useState(''),
    [directory, setDirectory] = useState(false),
    // The fleet runs to hundreds of Macs; show the busiest 15 unless asked.
    [allProviders, setAllProviders] = useState(false),
    // Request origins and provider locations run to hundreds of places: the top 20 unless asked
    // (Andrew, Oct 19).
    [allOrigins, setAllOrigins] = useState(false),
    [allLocations, setAllLocations] = useState(false),
    [providerQuery, setProviderQuery] = useState('');
  useEffect(() => {
    if (!screenActive || !pageVisible || (paused && data)) return;
    return startChartPolling({
      load: async (signal) => {
        const response = await fetch('/api/network', {
          signal,
          cache: 'no-store',
        });
        if (!response.ok) throw Error('Network connection interrupted.');
        const value: unknown = await response.json();
        if (!value || typeof value !== 'object' || Array.isArray(value))
          throw Error('Network returned an incomplete response.');
        return value;
      },
      onValue: (next) => {
        setData(
          (previous) => sanitizeNetworkResponse(next, previous) as NetworkState,
        );
        setError('');
      },
      onError: (error) => setError(error.message),
      intervalMs: 5000,
      repeat: !paused,
    });
  }, [paused, screenActive, pageVisible]);
  const { board, error: boardError } = useNetworkBoard(
    screenActive && pageVisible,
    paused,
  );
  const capacity = data?.capacity?.data?.models;
  const next = useNextHour(paused, capacity);
  const prices = new Map<string, ModelPrice>(
    (board?.prices.models ?? []).map((m) => [m.model, m]),
  );
  const day = board?.day;
  const totals = data?.totals?.data,
    stats = data?.stats?.data,
    models = [...(data?.capacity?.data?.models ?? [])].sort(
      (a, b) =>
        b.active_requests - a.active_requests ||
        b.queued_requests - a.queued_requests,
    );
  // One name per model across this screen: the model this Mac serves by the app's short name
  // (as on Models and the home), another variant of it with its quantization (the price list
  // has gemma-4-26b, -8bit and -qat-4bit).
  const idList = [
    ...new Set([...models.map((m) => m.id), ...prices.keys()]),
  ].join('\n');
  // Names read at each call: Darkbloom's catalog names can arrive after this list.
  const modelName = useMemo(() => {
    const ids = idList.split('\n').filter(Boolean);
    return networkLabels(serving, shortModel, (id) =>
      distinctLabels(ids, shortModel)(id),
    );
  }, [idList, serving]);
  const active = models.reduce((n, m) => n + m.active_requests, 0),
    queued = models.reduce((n, m) => n + m.queued_requests, 0);
  const demand = [
      ...(stats?.request_regions ?? stats?.request_locations ?? []),
    ].sort((a, b) => (b.requests ?? 0) - (a.requests ?? 0)),
    supply = [
      ...(stats?.provider_regions ?? stats?.provider_locations ?? []),
    ].sort((a, b) => (b.providers ?? 0) - (a.providers ?? 0));
  const unavailable = !stats;
  const shownProviders = directoryRows(
    stats?.providers ?? [],
    providerQuery,
    allProviders,
  );
  const composition = Object.values(
    (stats?.providers ?? []).reduce<
      Record<
        string,
        {
          chip: string;
          count: number;
          gpu: number;
          memory: number;
          serving: number;
        }
      >
    >((rows, p) => {
      const key = p.chip ?? 'Unknown';
      const row = rows[key] ?? {
        chip: key,
        count: 0,
        gpu: 0,
        memory: 0,
        serving: 0,
      };
      row.count++;
      row.gpu += p.gpu_cores ?? 0;
      row.memory += p.memory_gb ?? 0;
      if (p.status === 'serving') row.serving++;
      rows[key] = row;
      return rows;
    }, {}),
  ).sort((a, b) => b.count - a.count);
  const covered = day?.coveredSeconds ?? 0;
  const capacityFresh =
    data?.capacity?.status === 'ok' &&
    Date.now() / 1000 - (data.capacity.updatedAt ?? 0) < 90;
  return (
    <div className="network-view analysis-stack">
      {error && (
        <p role="alert" className="notice">
          {error} {data ? 'Showing the last loaded network snapshot.' : ''}{' '}
          {paused
            ? 'Resume the live view to retry.'
            : 'Retrying automatically.'}
        </p>
      )}
      {/* Paying work across Darkbloom vs. usual (Andrew, Oct 27): the tab's top view. */}
      <NetworkVolumePanel paused={paused} />
      {/* The network now: Darkbloom's console headline numbers, four stats in one card (spec
          §3 Stat), Darkbloom's own page as its footer link. */}
      <StdCard title="Network now" className="network-now">
        <dl className="stat-row">
          <div>
            <dt>Macs online</dt>
            <dd>{num(stats?.active_providers)}</dd>
            <dd>
              {unavailable ? 'Fleet figures unavailable' : 'On Darkbloom now'}
            </dd>
          </div>
          <div>
            <dt>Requests running</dt>
            <dd>{models.length ? num(active) : '—'}</dd>
            <dd>
              {paused
                ? 'View paused'
                : !models.length
                  ? 'Loading…'
                  : capacityFresh
                    ? `${num(queued)} waiting · ${models.length} models`
                    : `Last reading ${age(data?.capacity?.updatedAt)}`}
            </dd>
          </div>
          <div>
            <dt>Requests · {hoursText(covered)}</dt>
            <dd>{shortCount(day?.requests)}</dd>
            {totals?.jobs != null && (
              <dd>{shortCount(totals.jobs)} all time</dd>
            )}
          </div>
          <div>
            <dt>Tokens · {hoursText(covered)}</dt>
            <dd>
              {day?.promptTokens == null || day.outputTokens == null
                ? '—'
                : shortCount(day.promptTokens + day.outputTokens)}
            </dd>
            <dd>
              {day?.outputTokens == null
                ? `${shortCount(totals?.tokens)} all time`
                : `${shortCount(day.outputTokens)} written`}
            </dd>
          </div>
        </dl>
        <StdRows foot>
          <LinkRow
            label="Darkbloom’s network page"
            href="https://console.darkbloom.dev/stats"
          />
        </StdRows>
      </StdCard>
      <NetworkDemandPanel paused={paused} />
      <ModelsNow
        models={models}
        next={next.rows}
        prices={prices}
        label={modelName}
        error={next.error}
      />
      {/* Demand over time: Load per model; Activity by model (the same subject) is a fold at
          its foot (#traffic, the old Traffic screen's place). */}
      <ModelDemandPanel
        capacity={data?.capacity}
        paused={paused}
        hosting={hosting}
        more={(range) => (
          <LazyFold
            id="traffic"
            label="Activity by model"
            line="Requests by model, stacked over time"
          >
            <NetworkContributionsPanel paused={paused} bare range={range} />
            {data?.backfill?.error && (
              <p className="footnote">
                Historical traffic: {data.backfill.error}.{' '}
                {data.backfill.data?.windows.length
                  ? `Loaded ${data.backfill.data.windows.join(', ')} history; all saved samples remain available.`
                  : 'Retrying automatically.'}
              </p>
            )}
          </LazyFold>
        )}
      />
      {/* When demand comes: the purple day, then the busiest hours. */}
      <DemandDay model={model} paused={paused} />
      <WeeklyTraffic paused={paused} />
      {news}
      <FoldCard label="More about the network">
        {/* #price: every model's price, folded (pass 3: an owner's pay per hour is on Models;
            was one model's chart, Jason Gavris, Oct 6). */}
        <LazyFold
          id="price"
          label="What each model pays"
          line="Prices per word, and per hour on this Mac"
        >
          <ModelPrices
            board={board}
            next={next.rows}
            ready={next.loaded || !!next.error}
            serving={serving}
            label={modelName}
            paused={paused}
            error={boardError}
            bare
          />
        </LazyFold>
        <LazyFold
          id="top-accounts"
          label="Top accounts"
          line="Who earned the most in the last 24 hours"
        >
          <TopAccounts enabled={screenActive} paused={paused} bare />
        </LazyFold>
        <LazyFold
          id="fleet"
          label="The fleet"
          line="Where requests come from and where Macs are"
        >
          <div className="network-fleet">
            <div className="network-source-status">
              {(['capacity', 'series', 'totals', 'stats'] as const).map((k) => (
                <span
                  key={k}
                  className={
                    data?.[k]?.status === 'ok' ? 'connected' : 'pending'
                  }
                >
                  <i />
                  {k === 'capacity'
                    ? 'Model capacity'
                    : k === 'series'
                      ? 'Traffic'
                      : k === 'totals'
                        ? 'Totals'
                        : 'Geography & fleet'}{' '}
                  ·{' '}
                  {data?.[k]?.status === 'ok'
                    ? age(data[k]?.updatedAt)
                    : (data?.[k]?.error ?? 'Connecting')}
                </span>
              ))}
            </div>
            {data?.stats?.status !== 'ok' && (
              <output className="notice">
                {data?.stats?.error
                  ? `${data.stats.error}.`
                  : 'Connecting to detailed network statistics.'}{' '}
                {stats
                  ? 'Showing the last saved geography and fleet snapshot.'
                  : 'Darkbloom’s detailed statistics endpoint is unavailable, so geography and fleet details cannot be shown yet.'}{' '}
                The other network sources keep updating.
              </output>
            )}
            <div className="bottom-grid">
              <section className="panel">
                <div className="panel-heading">
                  <div>
                    <h2>Where requests come from</h2>
                  </div>
                </div>
                {demand.length ? (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Region</TableHead>
                        <TableHead className="numeric">Requests</TableHead>
                        <TableHead className="numeric">Output tokens</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(allOrigins ? demand : demand.slice(0, PLACES)).map(
                        (g, i) => (
                          <TableRow key={`${g.key}:${i}`}>
                            <TableCell>{location(g)}</TableCell>
                            <TableCell className="numeric">
                              {num(g.requests)}
                            </TableCell>
                            <TableCell className="numeric">
                              {num(g.completion_tokens)}
                            </TableCell>
                          </TableRow>
                        ),
                      )}
                    </TableBody>
                  </Table>
                ) : (
                  <div className="empty">
                    {unavailable
                      ? 'Waiting for the geography endpoint.'
                      : 'No regional demand data was published.'}
                  </div>
                )}
                {demand.length > PLACES && (
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => setAllOrigins((v) => !v)}
                  >
                    {allOrigins
                      ? `Show the top ${PLACES}`
                      : `Show all ${demand.length} places`}
                  </button>
                )}
                <p className="footnote">
                  Source window:{' '}
                  {stats?.location_window_hours
                    ? `${stats.location_window_hours} hours`
                    : 'not reported'}
                  . Unknown-location requests:{' '}
                  {num(stats?.unknown_request_location_requests)}. Privacy
                  suppression can limit location detail.
                </p>
              </section>
              <section className="panel">
                <div className="panel-heading">
                  <div>
                    <h2>Where Macs are</h2>
                  </div>
                </div>
                {supply.length ? (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Region</TableHead>
                        <TableHead className="numeric">Providers</TableHead>
                        <TableHead className="numeric">GPU cores</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(allLocations ? supply : supply.slice(0, PLACES)).map(
                        (g, i) => (
                          <TableRow key={`${g.key}:${i}`}>
                            <TableCell>{location(g)}</TableCell>
                            <TableCell className="numeric">
                              {num(g.providers)}
                            </TableCell>
                            <TableCell className="numeric">
                              {num(g.gpu_cores)}
                            </TableCell>
                          </TableRow>
                        ),
                      )}
                    </TableBody>
                  </Table>
                ) : (
                  <div className="empty">
                    {unavailable
                      ? 'Waiting for the provider-location endpoint.'
                      : 'No provider locations were published.'}
                  </div>
                )}
                {supply.length > PLACES && (
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => setAllLocations((v) => !v)}
                  >
                    {allLocations
                      ? `Show the top ${PLACES}`
                      : `Show all ${supply.length} places`}
                  </button>
                )}
                <p className="footnote">
                  Provider locations show supply. Request origins show demand.
                  Unlocated providers: {num(stats?.unknown_location_providers)}.
                </p>
              </section>
            </div>
            <section className="panel performance-panel">
              <div className="panel-heading">
                <div>
                  <h2>Network resources</h2>
                </div>
              </div>
              <div className="resource-grid">
                {[
                  ['GPU cores', num(stats?.total_gpu_cores)],
                  [
                    'Reported utilization',
                    stats?.network_utilization?.utilization != null
                      ? `${num(stats.network_utilization.utilization * 100, 1)}%`
                      : '—',
                  ],
                  // Network-wide, never this Mac's Tokens/hour (glossary, Oct 6).
                  [
                    'Network tokens/s (capacity)',
                    num(stats?.network_capacity_tps),
                  ],
                  ['Estimated power', `${num(stats?.active_power_watts)} W`],
                  ['CPU cores', num(stats?.total_cpu_cores)],
                  ['Unified memory', `${num(stats?.total_memory_gb)} GB`],
                  [
                    'Memory bandwidth',
                    `${num(stats?.total_bandwidth_gbs)} GB/s`,
                  ],
                  ['Total tokens served', num(totals?.tokens)],
                  ['Active accounts', num(totals?.active_accounts)],
                  [
                    'Network earnings, all time',
                    money(totals ? totals.earnings_micro_usd / 1e6 : null),
                  ],
                  [
                    'Inference earnings',
                    money(totals ? totals.work_earnings_micro_usd / 1e6 : null),
                  ],
                  [
                    'Base rewards',
                    money(
                      totals ? totals.reward_earnings_micro_usd / 1e6 : null,
                    ),
                  ],
                ].map(([label, value]) => (
                  <div key={label}>
                    <span>{label}</span>
                    <strong>{value}</strong>
                  </div>
                ))}
              </div>
              {composition.length > 0 && (
                <div className="network-composition">
                  <h3>Hardware composition</h3>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Chip</TableHead>
                        <TableHead className="numeric">Machines</TableHead>
                        <TableHead className="numeric">Serving</TableHead>
                        <TableHead className="numeric">GPU cores</TableHead>
                        <TableHead className="numeric">Memory</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {composition.map((c) => (
                        <TableRow key={c.chip}>
                          <TableCell>{c.chip}</TableCell>
                          <TableCell className="numeric">
                            {num(c.count)}
                          </TableCell>
                          <TableCell className="numeric">
                            {num(c.serving)}
                          </TableCell>
                          <TableCell className="numeric">
                            {num(c.gpu)}
                          </TableCell>
                          <TableCell className="numeric">
                            {num(c.memory)} GB
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
              {!!stats?.request_flows?.length && (
                <div className="network-composition">
                  <h3>Request routes</h3>
                  <div className="process-scroll">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Origin</TableHead>
                          <TableHead>Provider region</TableHead>
                          <TableHead className="numeric">Requests</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {[...stats.request_flows]
                          .sort((a, b) => b.requests - a.requests)
                          .map((f, i) => (
                            <TableRow key={`${f.key}:${i}`}>
                              <TableCell>{location(f.from)}</TableCell>
                              <TableCell>{location(f.to)}</TableCell>
                              <TableCell className="numeric">
                                {num(f.requests)}
                              </TableCell>
                            </TableRow>
                          ))}
                      </TableBody>
                    </Table>
                  </div>
                </div>
              )}
              <Collapsible open={directory} onOpenChange={setDirectory}>
                <CollapsibleTrigger className="expand-button">
                  Explore provider directory · {num(stats?.providers?.length)}
                </CollapsibleTrigger>
                <CollapsibleContent>
                  {directory &&
                    (stats?.providers?.length ? (
                      <>
                        <input
                          type="search"
                          className="provider-search"
                          aria-label="Find a Mac by chip, model or id"
                          placeholder="Find a Mac by chip, model or id"
                          value={providerQuery}
                          autoComplete="off"
                          spellCheck={false}
                          maxLength={80}
                          onChange={(e) => setProviderQuery(e.target.value)}
                        />
                        <div className="process-scroll">
                          <Table>
                            <TableHeader>
                              <TableRow>
                                <TableHead>Provider</TableHead>
                                <TableHead>Chip</TableHead>
                                <TableHead className="numeric">
                                  Memory
                                </TableHead>
                                <TableHead>Trust</TableHead>
                                <TableHead>Routing</TableHead>
                                <TableHead className="numeric">
                                  GPU cores
                                </TableHead>
                                <TableHead className="numeric">
                                  Decode tok/s
                                </TableHead>
                                <TableHead className="numeric">
                                  Requests served
                                </TableHead>
                                <TableHead className="numeric">
                                  Output tokens
                                </TableHead>
                                <TableHead>Current model</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {shownProviders.rows.map((p, i) => (
                                <TableRow key={`${p.id}:${i}`}>
                                  <TableCell title={p.id}>
                                    {p.id?.slice(0, 12)}
                                  </TableCell>
                                  <TableCell>
                                    {p.chip ?? p.hardware_chip ?? '—'}
                                  </TableCell>
                                  <TableCell className="numeric">
                                    {num(p.memory_gb)} GB
                                  </TableCell>
                                  <TableCell>{p.trust_level ?? '—'}</TableCell>
                                  <TableCell>
                                    {p.routable == null
                                      ? '—'
                                      : p.routable
                                        ? 'Ready'
                                        : 'Unavailable'}
                                  </TableCell>
                                  <TableCell className="numeric">
                                    {num(p.gpu_cores)}
                                  </TableCell>
                                  <TableCell className="numeric">
                                    {num(p.decode_tps, 1)}
                                  </TableCell>
                                  <TableCell className="numeric">
                                    {num(p.requests_served)}
                                  </TableCell>
                                  <TableCell className="numeric">
                                    {num(p.tokens_generated)}
                                  </TableCell>
                                  <TableCell>
                                    {p.current_model
                                      ? shortModel(p.current_model)
                                      : '—'}
                                  </TableCell>
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                          {shownProviders.searching &&
                            !shownProviders.rows.length && (
                              <p className="footnote">No Mac matches.</p>
                            )}
                          {!shownProviders.searching &&
                            stats.providers.length > 15 && (
                              <button
                                type="button"
                                className="text-link"
                                onClick={() => setAllProviders((v) => !v)}
                              >
                                {allProviders
                                  ? 'Show the busiest 15'
                                  : `Show all ${stats.providers.length} Macs`}
                              </button>
                            )}
                        </div>
                      </>
                    ) : (
                      <p className="footnote">
                        Provider details will appear when the statistics
                        endpoint responds.
                      </p>
                    ))}
                </CollapsibleContent>
              </Collapsible>
            </section>
          </div>
        </LazyFold>
      </FoldCard>
      <p className="footnote network-footer">
        Prices and network totals are Darkbloom’s public figures. Load, next
        hour and busy hours are this app’s samples.
      </p>
    </div>
  );
}
