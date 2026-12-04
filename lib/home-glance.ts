// The Earnings home's glance (1.63, Andrew Oct 18): "is my Mac OK" in one banner, the last hour
// in one card, one row per Mac. The words and states are My Macs' (lib/my-macs.ts macState,
// lib/glossary.ts); this file only chooses the banner and the one-line texts.
import { CARDS, validCounts, type FleetCounts } from './fleet';
import {
  PAUSE_BYS,
  PAUSE_NEXT,
  PROBLEM_STATES,
  pauseLine,
  type MacState,
  type PauseBy,
} from './glossary';
import { macState, pausedBy } from './my-macs';

/** What the home reads of a fleet row (GET /api/machines?hours=1, native/machines.py). */
export type GlanceMac = {
  installation: string;
  name: string;
  local: boolean;
  status: string;
  report: {
    models: string[];
    ready: boolean;
    switching: boolean;
    ratePerHour: number | null;
    recentPaidJobs?: number | null;
    reason?: string | null;
    pause?: string | null;
  } | null;
};

export type GlanceFleet = {
  machines: GlanceMac[];
  /** More than CARDS Macs (GET /api/machines?view=summary): no rows, only the counts and the
   * first few Macs that need a look (native/machines.py `summary`). */
  table?: boolean;
  total?: number;
  counts?: FleetCounts;
  /** Macs in a state the banner names (Stopped, Offline, Can't reach, Not earning), and Macs
   * with a state at all. */
  problems?: number;
  counted?: number;
  attention?: { installation: string; name: string; state: string }[];
  /** Macs whose Darkbloom is held on purpose (they are not in `problems`), and the first few
   * (native/machines.py `summary`). A bigger fleet's banner says them calmly. */
  paused?: number;
  pausedMacs?: { installation: string; name: string; by: PauseBy }[];
  /** Inference pay of the hour asked for, all Macs counted (null when unknown). */
  knownInferenceUsd?: number | null;
};

export function validGlanceFleet(v: unknown): v is GlanceFleet {
  const d = v as { machines?: unknown };
  const usd = (v as GlanceFleet | null)?.knownInferenceUsd;
  const table = (v as GlanceFleet | null)?.table === true;
  const t = v as GlanceFleet;
  return (
    !!d &&
    (usd == null || Number.isFinite(usd)) &&
    Array.isArray(d.machines) &&
    (table
      ? d.machines.length === 0 &&
        validCounts(t.counts) &&
        Number.isInteger(t.total) &&
        (t.total as number) > CARDS &&
        Number.isInteger(t.problems) &&
        Number.isInteger(t.counted) &&
        Array.isArray(t.attention) &&
        t.attention.every(
          (a) => typeof a?.name === 'string' && typeof a?.state === 'string',
        ) &&
        // An older Mac sends neither: no Mac is held on purpose.
        (t.paused === undefined || Number.isInteger(t.paused)) &&
        (t.pausedMacs === undefined ||
          (Array.isArray(t.pausedMacs) &&
            t.pausedMacs.every(
              (p) =>
                typeof p?.name === 'string' &&
                (PAUSE_BYS as readonly unknown[]).includes(p.by),
            )))
      : d.machines.length > 0 && d.machines.length <= CARDS) &&
    d.machines.every((m) => {
      const mac = m as GlanceMac;
      return (
        !!mac &&
        typeof mac.name === 'string' &&
        typeof mac.installation === 'string' &&
        typeof mac.local === 'boolean' &&
        typeof mac.status === 'string' &&
        (mac.report === null ||
          (!!mac.report &&
            Array.isArray(mac.report.models) &&
            mac.report.models.every((x) => typeof x === 'string')))
      );
    })
  );
}

export const stateOf = (mac: GlanceMac): MacState | null =>
  macState(mac.status, mac.report);

export type GlanceBanner = {
  tone: 'ok' | 'attention' | 'neutral';
  title: string;
  /** Names of the Macs that need a look, for the attention banner. */
  detail: string;
  /** Count of Macs in an earning state (Serving) over the Macs counted. */
  serving: number;
  total: number;
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** The banner: green when every Mac serves, amber when one is stopped, not earning, offline or
 * unreachable (naming it), grey for the rest (idle, loading, switching: not a fault). A Mac held
 * on purpose (Pause on battery, Pause now, an add-on) is grey too, "Paused for power": it is
 * stopped to the other Macs, but nothing is wrong (Andrew, Oct 27). */
export function glanceBanner(
  macs: GlanceMac[],
  /** This Mac works on a request now (lib/working-line title): said instead of waiting. */
  working: string | null = null,
): GlanceBanner {
  const states = macs.map((mac) => ({
    mac,
    state: stateOf(mac),
    by: pausedBy(mac.status, mac.report),
  }));
  const counted = states.filter((s) => s.state !== null);
  const attention = counted.filter(
    (s) => !s.by && PROBLEM_STATES.includes(s.state as MacState),
  );
  return bannerOf(
    counted.filter((s) => s.state === 'Serving').length,
    counted.length,
    attention.map((s) => ({ name: s.mac.name, state: s.state as string })),
    attention.length,
    working,
    counted
      .filter((s) => s.by)
      .map((s) => ({ name: s.mac.name, by: s.by as PauseBy })),
  );
}

/** The same banner for a fleet too big for rows: from the Mac's own counts and the first few
 * Macs that need a look. */
export function tableBanner(
  fleet: GlanceFleet,
  working: string | null = null,
): GlanceBanner {
  return bannerOf(
    fleet.counts?.serving ?? 0,
    fleet.counted ?? 0,
    (fleet.attention ?? []).map((a) => ({ name: a.name, state: a.state })),
    fleet.problems ?? 0,
    working,
    (fleet.pausedMacs ?? []).map((p) => ({ name: p.name, by: p.by })),
    fleet.paused ?? 0,
  );
}

function bannerOf(
  serving: number,
  total: number,
  /** The Macs that need a look, the first few; `problems` is how many there are. */
  named: { name: string; state: string }[],
  problems: number,
  working: string | null,
  /** The Macs held on purpose, the first few; `pausedCount` is how many there are. */
  paused: { name: string; by: PauseBy }[] = [],
  pausedCount: number = paused.length,
): GlanceBanner {
  if (problems)
    return {
      tone: 'attention',
      title: `${plural(problems, 'Mac')} ${problems === 1 ? 'needs' : 'need'} attention`,
      detail:
        problems === 1
          ? `${named[0].name} is ${named[0].state.toLowerCase()}`
          : named.map((a) => a.name).join(', ') +
            (problems > named.length
              ? ` and ${problems - named.length} more`
              : ''),
      serving,
      total,
    };
  if (total > 0 && serving === total)
    return {
      tone: 'ok',
      title: 'All good',
      detail: `${serving} of ${total} ${total === 1 ? 'Mac' : 'Macs'} earning`,
      serving,
      total,
    };
  if (pausedCount > 0) {
    const one = pausedCount === 1 ? paused[0] : undefined;
    return {
      tone: 'neutral',
      title:
        working ??
        (one ? pauseLine(one.by) : `${plural(pausedCount, 'Mac')} paused`),
      detail:
        (one
          ? `${one.name} ${PAUSE_NEXT[one.by]}`
          : paused.map((p) => p.name).join(', ') +
            (pausedCount > paused.length
              ? `${paused.length ? ' and ' : ''}${pausedCount - paused.length} more`
              : '')) +
        (total > 1 ? ` · ${serving} of ${total} Macs earning` : ''),
      serving,
      total,
    };
  }
  return {
    tone: 'neutral',
    title: working ?? (total ? 'Waiting for paid jobs' : 'Reading your Macs'),
    detail: total
      ? `${serving} of ${total} ${total === 1 ? 'Mac' : 'Macs'} earning`
      : '',
    serving,
    total,
  };
}

/** "Last paid job 2 min ago" from the last credit's time; "No paid job in this hour" when none. */
export function lastPaidText(
  creditTimes: readonly number[],
  now: number,
  age: (at: number, now: number) => string,
): string {
  const times = creditTimes.filter((t) => Number.isFinite(t) && t <= now + 60);
  if (!times.length) return 'No paid job in the last hour';
  return `Last paid job ${age(Math.max(...times), now)}`;
}

/** Credits inside the last hour: the pulse keeps the recent ones, so count by time. */
export const creditsInLastHour = (
  creditTimes: readonly number[],
  now: number,
): number => creditTimes.filter((t) => t > now - 3600 && t <= now + 60).length;
