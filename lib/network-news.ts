// Network news (native/model_catalog_watch.py, GET/POST /api/network/news): models
// joining or leaving Darkbloom and big swings in how many Macs keep a model warm,
// from the public data the app already fetches. Pure shaping; the panel is
// components/dashboard/network-news.tsx.
import { approx } from './approx';
import type { Expected } from './expected-pay';
import { modelLabel } from './model-label';
import { REASON_TEXT, type TurnAway } from './network-demand';
import { rate } from './optimizer-manager';

export type NewsKind = 'new' | 'left' | 'collapse' | 'surge' | 'need' | 'moved';
const kinds: readonly string[] = [
  'new',
  'left',
  'collapse',
  'surge',
  'need',
  'moved',
];

export type NewsItem = {
  at: number;
  kind: NewsKind;
  model: string;
  /** A dropped model this Mac still offers, or has downloaded. */
  here: 'offered' | 'downloaded' | null;
  /** A new model still on the capacity list (counts and $/h are live). */
  current: boolean;
  macs?: number | null;
  warm?: number | null;
  serving?: number | null;
  demand?: number | null;
  returned?: boolean;
  before?: number | null;
  after?: number | null;
  usdPerHour?: number | null;
  low?: number | null;
  high?: number | null;
  providers?: number | null;
  source?: string | null;
  /** 'need' (1.64, a model this Mac offers that Darkbloom's models file says is short of machines,
   * derived by the backend each time): the hours its rule held of the last published hours, the
   * share turned away and why, its machines loaded and the share busy. */
  needHours?: number | null;
  needOf?: number | null;
  turnedAway?: number | null;
  reason?: TurnAway | null;
  machines?: number | null;
  busy?: number | null;
  /** 'moved' (a build this Mac offers that Darkbloom moved its model off, derived by the backend
   * each time): the build the model uses now. `model` is the build on this Mac. */
  to?: string | null;
};

export type NewsPush = {
  enabled: boolean;
  mutedUntil: number | null;
  lastSentAt: number | null;
  perDay: number;
  available: boolean;
};

export type NetworkNews = {
  schema: 1;
  at: number;
  watchingSince: number | null;
  items: NewsItem[];
  push: NewsPush;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const optionalNumber = (v: unknown) => v == null || finite(v);
const time = (v: unknown) => v === null || finite(v);

function validItem(v: unknown): v is NewsItem {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  return (
    finite(r.at) &&
    typeof r.kind === 'string' &&
    kinds.includes(r.kind) &&
    typeof r.model === 'string' &&
    r.model.length > 0 &&
    r.model.length <= 200 &&
    (r.here === null || r.here === 'offered' || r.here === 'downloaded') &&
    typeof r.current === 'boolean' &&
    [
      'macs',
      'warm',
      'serving',
      'demand',
      'before',
      'after',
      'usdPerHour',
      'low',
      'high',
      'providers',
      'needHours',
      'needOf',
      'turnedAway',
      'machines',
      'busy',
    ].every((k) => optionalNumber(r[k])) &&
    (r.reason == null ||
      (typeof r.reason === 'string' && r.reason in REASON_TEXT)) &&
    (r.returned == null || typeof r.returned === 'boolean') &&
    (r.source == null || typeof r.source === 'string') &&
    (r.kind === 'moved'
      ? typeof r.to === 'string' && r.to.length > 0 && r.to.length <= 200
      : r.to == null)
  );
}

export function validNetworkNews(v: unknown): v is NetworkNews {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const r = v as Record<string, unknown>;
  const push = r.push as Record<string, unknown> | null;
  return (
    r.schema === 1 &&
    finite(r.at) &&
    time(r.watchingSince) &&
    Array.isArray(r.items) &&
    r.items.length <= 50 &&
    r.items.every(validItem) &&
    !!push &&
    typeof push === 'object' &&
    typeof push.enabled === 'boolean' &&
    time(push.mutedUntil) &&
    time(push.lastSentAt) &&
    finite(push.perDay) &&
    typeof push.available === 'boolean'
  );
}

/** Offered models Darkbloom's catalog doesn't list: the network sends them no work.
 * (The optimizer's model list is the catalog; the provider's offer comes from Darkbloom.) */
export function modelsNotInCatalog(
  offered: readonly unknown[] | undefined,
  catalog: readonly { id: string }[] | undefined,
): string[] {
  const listed = new Set((catalog ?? []).map((m) => m.id));
  return (offered ?? []).filter(
    (id): id is string =>
      typeof id === 'string' && id.length > 0 && !listed.has(id),
  );
}

export type NewsLine = {
  key: string;
  kind: NewsKind;
  at: number;
  title: string;
  facts: string[];
  /** A dropped model that is still on this Mac, or a build Darkbloom moved its model off, in
   * plain words (no Terminal command). */
  flag: { text: string } | null;
  /** A new model's pay figure is the Manager's next-hour estimate (Andrew Oct 29: one figure a
   * model), so the line carries its source for the tag; null when it shows none. */
  source: Expected | null;
};

const percent = (v: number) =>
  `${(v * 100).toLocaleString('en-US', { maximumFractionDigits: v < 0.1 ? 1 : 0 })}%`;
const plural = (n: number, word: string) =>
  `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;

/** One line per news item, newest first. `offeredNotInCatalog` (from the provider's own
 * report) flags a dropped model even when the backend's copy of the offer is older. */
export function newsLines(
  news: NetworkNews | null,
  options: {
    offeredNotInCatalog?: readonly string[];
    names?: Record<string, string>;
    /** The Manager's expected pay per model (lib/expected-pay). */
    expected?: ReadonlyMap<string, Expected> | null;
  } = {},
): NewsLine[] {
  if (!news) return [];
  const label = (id: string) => options.names?.[id] || modelLabel(id);
  const offCatalog = new Set(options.offeredNotInCatalog ?? []);
  const newest = new Set<string>();
  return news.items.map((item, i) => {
    // A "needs machines" line is a reading of now: it never makes an older line history.
    const latest = !newest.has(item.model);
    if (item.kind !== 'need' && item.kind !== 'moved') newest.add(item.model);
    const name = label(item.model);
    const facts: string[] = [];
    let title: string;
    let flag: NewsLine['flag'] = null;
    let source: Expected | null = null;
    if (item.kind === 'new') {
      title = `${item.returned ? 'Back on the network' : 'New model on the network'}: ${name}`;
      const macs = item.warm ?? item.serving ?? item.macs;
      if (finite(macs)) facts.push(`${plural(macs, 'Mac')} serving`);
      // The newest line for the model shows the Manager's figure now; the network-evidence rate
      // the line was written with is a second estimate and is no longer shown.
      const e = latest ? options.expected?.get(item.model) : undefined;
      if (e) source = e;
      facts.push(
        e
          ? `${approx(rate(e.usdPerHour))} here, the Manager's estimate`
          : 'no ¢/h estimate yet',
      );
      if (finite(item.demand) && item.demand > 0)
        facts.push(`${plural(item.demand, 'request')} in flight`);
    } else if (item.kind === 'left') {
      title = `Left Darkbloom’s catalog: ${name}`;
      if (finite(item.macs)) facts.push(`it had ${plural(item.macs, 'Mac')}`);
      const here =
        item.here ?? (latest && offCatalog.has(item.model) ? 'offered' : null);
      if (here === 'offered')
        flag = {
          text: 'This Mac still offers it; it gets no work while out of the catalog.',
        };
      else if (here === 'downloaded')
        flag = {
          text: 'It is still downloaded here, ready if it comes back.',
        };
    } else if (item.kind === 'need') {
      title = `Darkbloom says it needs machines: ${name}`;
      if (finite(item.needHours) && finite(item.needOf) && item.needOf > 0)
        facts.push(
          `short in ${item.needHours} of the last ${item.needOf} hours`,
        );
      if (finite(item.turnedAway) && item.turnedAway > 0)
        facts.push(
          `${percent(item.turnedAway)} of requests turned away${item.reason ? ` (${REASON_TEXT[item.reason]})` : ''}`,
        );
      if (finite(item.machines))
        facts.push(
          `${item.machines.toLocaleString('en-US', { maximumFractionDigits: item.machines < 10 ? 1 : 0 })} machines${finite(item.busy) ? `, ${percent(item.busy)} busy` : ''}`,
        );
    } else if (item.kind === 'moved') {
      title = `Darkbloom moved ${name} to a new build`;
      if (item.to)
        facts.push(`new build: ${item.to}`, `this Mac: ${item.model}`);
      flag = {
        text: 'This Mac still serves the old build, which now gets leftover requests only. Pick this model again in Darkbloom to move to the new build.',
      };
    } else {
      title = `${item.kind === 'collapse' ? 'Fewer' : 'More'} Macs serving ${name}`;
      if (finite(item.before) && finite(item.after))
        facts.push(
          `${Math.round(item.before).toLocaleString('en-US')} → ${Math.round(item.after).toLocaleString('en-US')} Macs serving it in 15 min`,
        );
    }
    return {
      key: `${item.kind}-${item.model}-${item.at}-${i}`,
      kind: item.kind,
      at: item.at,
      title,
      facts,
      flag,
      source,
    };
  });
}

/** The closed panel's one-line summary. Its count and window are the list's own: every line
 * shown, since the oldest one's day (UI review, Oct 6: "4 changes this week" over 5 lines from
 * Sep 28-30). */
export function newsSummary(
  news: NetworkNews | null,
  lines: NewsLine[],
  now: number,
): string {
  if (!news) return 'Not available yet';
  const moved = lines.filter((l) => l.kind === 'moved').length;
  if (moved) return `${plural(moved, 'model')} moved to a new build`;
  const flagged = lines.filter((l) => l.flag).length;
  if (flagged) return `${plural(flagged, 'dropped model')} still on this Mac`;
  // "Needs machines" lines are Darkbloom's reading of now, not a change: counted apart.
  const changes = lines.filter((l) => l.kind !== 'need');
  const short = lines.length - changes.length;
  const needs = short ? plural(short, 'model') + ' short of machines' : '';
  if (changes.length) {
    const oldest = new Date(Math.min(...changes.map((l) => l.at)) * 1000);
    const since =
      oldest.toDateString() === new Date(now * 1000).toDateString()
        ? 'today'
        : `since ${oldest.toLocaleDateString([], { month: 'short', day: 'numeric' })}`;
    return `${plural(changes.length, 'change')} ${since}${needs ? ` · ${needs}` : ''}`;
  }
  if (needs) return needs;
  return news.watchingSince == null
    ? 'Starting to watch the network'
    : 'No changes';
}

/** What the phone notice setting does now (what it is: the card's ⓘ). */
export function pushText(push: NewsPush, now: number): string {
  if (!push.enabled) return 'Off.';
  if (push.mutedUntil != null && push.mutedUntil > now)
    return `Muted until ${new Date(push.mutedUntil * 1000).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })}.`;
  return 'On · at most one a day.';
}
