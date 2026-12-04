// Find Macs on the Tailscale network and add them together (native/bulk_macs.py has the last
// word). The page asks the dashboard Mac to search, shows what answered, and sends the ticked
// ones back in one request.
import { isPeerOrigin, normalizeOrigin } from './phone-access';

/** Macs added in one press (bulk_macs.MAX_ADD). */
export const MAX_ADD = 100;

export type FoundStatus =
  | 'ready'
  | 'added'
  | 'this-mac'
  | 'duplicate'
  | 'refused'
  | 'old'
  | 'unreadable'
  | 'silent';
export type FoundMac = {
  host: string;
  url: string | null;
  name: string;
  chip: string | null;
  memoryGB: number | null;
  installation: string | null;
  status: FoundStatus;
  reason: string | null;
};
export type AddStatus =
  | 'added'
  | 'already'
  | 'duplicate'
  | 'failed'
  | 'invalid'
  | 'limit';
export type AddedMac = {
  url: string;
  name: string | null;
  status: AddStatus;
  reason: string | null;
};
export type Skipped = {
  offline: number;
  notMac: number;
  otherAccount: number;
  noAddress: number;
  truncated: number;
};
export type Job = {
  id: string;
  kind: 'discover' | 'add';
  state: 'running' | 'done' | 'failed';
  total: number;
  done: number;
  error: string | null;
  limit: number;
  /** Slots left in My Macs when the job ended. */
  room?: number;
  skipped?: Skipped;
  rows: (FoundMac | AddedMac)[];
};

const FOUND: readonly string[] = [
  'ready',
  'added',
  'this-mac',
  'duplicate',
  'refused',
  'old',
  'unreadable',
  'silent',
];
const ADDED: readonly string[] = [
  'added',
  'already',
  'duplicate',
  'failed',
  'invalid',
  'limit',
];

/** The reply of a search or add call, or null when it is not one this page understands. */
export function readJob(value: unknown): Job | null {
  const job = (value as { job?: unknown } | null)?.job as
    | Job
    | null
    | undefined;
  if (
    !job ||
    typeof job !== 'object' ||
    typeof job.id !== 'string' ||
    (job.kind !== 'discover' && job.kind !== 'add') ||
    !['running', 'done', 'failed'].includes(job.state) ||
    !Number.isFinite(job.total) ||
    !Number.isFinite(job.done) ||
    !Array.isArray(job.rows)
  )
    return null;
  const kinds = job.kind === 'add' ? ADDED : FOUND;
  const rows = job.rows.filter(
    (r) =>
      !!r &&
      // A Mac added without a name has none until it is read.
      (typeof r.name === 'string' || (job.kind === 'add' && r.name === null)) &&
      kinds.includes((r as { status: string }).status),
  );
  return { ...job, rows };
}

export const foundRows = (job: Job | null): FoundMac[] =>
  job?.kind === 'discover' ? (job.rows as FoundMac[]) : [];
export const addedRows = (job: Job | null): AddedMac[] =>
  job?.kind === 'add' ? (job.rows as AddedMac[]) : [];
/** Found Macs that can be added: ready, with an address this page and My Macs accept. */
export const readyRows = (rows: FoundMac[]): FoundMac[] =>
  rows.filter((r) => r.status === 'ready' && isPeerOrigin(r.url));

/** How many can be ticked: one press adds at most MAX_ADD, and My Macs has `room` slots. */
export const tickCap = (room: number): number =>
  Math.max(0, Math.min(MAX_ADD, Math.floor(room)));

/** Select all: the first ready Macs, as many as can be added. */
export function selectAll(rows: FoundMac[], room: number): Set<string> {
  return new Set(
    readyRows(rows)
      .slice(0, tickCap(room))
      .map((r) => r.url as string),
  );
}

/** Tick or untick one Mac; ticking stops at the cap. */
export function toggle(
  selected: ReadonlySet<string>,
  url: string,
  room: number,
): Set<string> {
  const next = new Set(selected);
  if (next.has(url)) next.delete(url);
  else if (next.size < tickCap(room)) next.add(url);
  return next;
}

/** The add request: the ticked Macs, in the order they are listed. */
export function addBody(rows: FoundMac[], selected: ReadonlySet<string>) {
  return {
    action: 'add-many',
    peers: readyRows(rows)
      .filter((r) => selected.has(r.url as string))
      .slice(0, MAX_ADD)
      .map((r) => ({ url: r.url as string, name: r.name.slice(0, 48) })),
  };
}

const plural = (n: number, one: string, many = `${one}s`) =>
  `${n} ${n === 1 ? one : many}`;

/** What was left out of the search, in one line ("" when nothing was). */
export function skippedLine(skipped: Skipped | undefined): string {
  if (!skipped) return '';
  const parts = [
    skipped.offline && `${skipped.offline} offline`,
    skipped.notMac &&
      `${skipped.notMac} not ${skipped.notMac === 1 ? 'a Mac' : 'Macs'}`,
    skipped.otherAccount && `${skipped.otherAccount} on other accounts`,
    skipped.noAddress && `${skipped.noAddress} without a Tailscale name`,
    skipped.truncated && `${skipped.truncated} past the first 1,000`,
  ].filter(Boolean);
  return parts.length ? `Not checked: ${parts.join(', ')}.` : '';
}

/** The Macs that answered but cannot be added (or did not answer), grouped by why. */
export function notReady(rows: FoundMac[]) {
  const order: FoundStatus[] = [
    'refused',
    'old',
    'unreadable',
    'silent',
    'duplicate',
    'added',
  ];
  return order
    .map((status) => ({
      status,
      rows: rows.filter((r) => r.status === status),
    }))
    .filter((g) => g.rows.length > 0);
}

/** How an add ended, in one line. */
export function addLine(rows: AddedMac[]): string {
  const count = (s: AddStatus) => rows.filter((r) => r.status === s).length;
  const added = count('added');
  const other = rows.length - added - count('already');
  const already = count('already');
  const parts = [
    `Added ${plural(added, 'Mac')}.`,
    already ? `${already} already in My Macs.` : '',
    other ? `${other} could not be added.` : '',
  ].filter(Boolean);
  return parts.join(' ');
}

/** A pasted list, one Mac a line: an address, with or without a name beside it. Returns the
 * Macs to send and the lines that had no Tailscale address. */
export function parseList(text: string): {
  peers: { url: string; name?: string }[];
  bad: string[];
} {
  const peers: { url: string; name?: string }[] = [];
  const bad: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const found =
      /(?:https?:\/\/)?[a-z0-9-]+\.[a-z0-9-]+\.ts\.net(?::\d+)?(?:\/\S*)?/i.exec(
        line,
      );
    const url = found
      ? normalizeOrigin(
          /^https?:\/\//i.test(found[0]) ? found[0] : `https://${found[0]}`,
        )
      : '';
    if (!found || !isPeerOrigin(url.toLowerCase())) {
      bad.push(line.slice(0, 60));
      continue;
    }
    const name = (
      line.slice(0, found.index) + line.slice(found.index + found[0].length)
    )
      .replace(/^[\s,;:|\t-]+|[\s,;:|\t-]+$/g, '')
      .slice(0, 48);
    peers.push(
      name ? { url: url.toLowerCase(), name } : { url: url.toLowerCase() },
    );
  }
  return { peers, bad };
}
