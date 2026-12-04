// More › This Mac › Disk writes: what Darkbloom and this Mac wrote to the SSD in the last 24
// hours (native/disk_writes.py, GET /api/disk-writes), and the note before starting a Qwen
// model. Sizes are decimal (GB = 10⁹ bytes), as macOS and drive makers count.

export type DiskWrites = {
  available: boolean;
  windowSeconds: number;
  /** Seconds of the window the counters were read for. */
  countedSeconds: number;
  /** null: not known. */
  darkbloomBytes: number | null;
  macBytes: number | null;
  /** Darkbloom's own total above this reads amber. */
  heavyBytes: number;
};

const count = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n) && n >= 0;
const countOrNull = (n: unknown): n is number | null => n === null || count(n);

/** The answer when it is whole; null otherwise (and {available: false} on a Mac that doesn't
 * count). */
export function readDiskWrites(value: unknown): DiskWrites | null {
  const r = value as Record<string, unknown> | null;
  if (!r || typeof r !== 'object') return null;
  if (r.available === false)
    return {
      available: false,
      windowSeconds: 0,
      countedSeconds: 0,
      darkbloomBytes: null,
      macBytes: null,
      heavyBytes: 0,
    };
  if (
    r.available !== true ||
    !count(r.windowSeconds) ||
    !r.windowSeconds ||
    !count(r.countedSeconds) ||
    !countOrNull(r.darkbloomBytes) ||
    !countOrNull(r.macBytes) ||
    !count(r.heavyBytes) ||
    !r.heavyBytes
  )
    return null;
  return r as DiskWrites;
}

/** "85 GB", "1.7 TB", "230 MB": one decimal under 10, none above. */
export function bytesText(bytes: number): string {
  const [value, unit] =
    bytes >= 1e12
      ? [bytes / 1e12, 'TB']
      : bytes >= 1e9
        ? [bytes / 1e9, 'GB']
        : [bytes / 1e6, 'MB'];
  return `${value < 10 && unit !== 'MB' ? Math.round(value * 10) / 10 : Math.round(value)} ${unit}`;
}

/** Counting under this much of the window says so. */
const FULL_SECONDS = 23 * 3600;

export const DISK_WRITES_INFO =
  'What macOS counted written to this Mac’s SSD in the last 24 hours. Darkbloom is its own share; This Mac is every app together.';

export type DiskWritesView = {
  state: 'unavailable' | 'counting' | 'ok';
  /** Darkbloom's total is over the line: amber, with `line`. */
  heavy: boolean;
  /** The two bars, on one scale; a row without a number is left out. */
  rows: { key: 'darkbloom' | 'mac'; label: string; text: string; share: number }[];
  line: string | null;
  /** "Counted for 6 h so far." while under about 23 h are counted. */
  counted: string | null;
  info: string;
};

export function diskWritesView(d: DiskWrites | null): DiskWritesView {
  const none = (state: 'unavailable' | 'counting'): DiskWritesView => ({
    state,
    heavy: false,
    rows: [],
    line: null,
    counted: null,
    info: DISK_WRITES_INFO,
  });
  if (!d || !d.available) return none('unavailable');
  if (d.darkbloomBytes === null && d.macBytes === null) return none('counting');
  const heavy = d.darkbloomBytes !== null && d.darkbloomBytes >= d.heavyBytes;
  const top = Math.max(d.darkbloomBytes ?? 0, d.macBytes ?? 0, 1);
  const rows: DiskWritesView['rows'] = [];
  if (d.darkbloomBytes !== null)
    rows.push({
      key: 'darkbloom',
      label: 'Darkbloom',
      text: bytesText(d.darkbloomBytes),
      share: d.darkbloomBytes / top,
    });
  if (d.macBytes !== null)
    rows.push({
      key: 'mac',
      label: 'This Mac',
      text: bytesText(d.macBytes),
      share: d.macBytes / top,
    });
  const minutes = Math.round(d.countedSeconds / 60);
  return {
    state: 'ok',
    heavy,
    rows,
    line: heavy
      ? `Darkbloom wrote over ${bytesText(d.heavyBytes)}. Heavy writing wears your SSD faster.`
      : null,
    counted:
      d.countedSeconds >= FULL_SECONDS
        ? null
        : `Counted for ${minutes >= 90 ? `${Math.round(minutes / 60)} h` : `${Math.max(1, minutes)} min`} so far.`,
    info: `${DISK_WRITES_INFO} Amber above ${bytesText(d.heavyBytes)} for Darkbloom.`,
  };
}

/** The note above Confirm (and Try it) when a model that is not running yet is Qwen. Qwen's SSD
 * prompt cache rewrites the whole prompt each turn: 3 to 4 GB per long Qwen 3.8 request
 * (Layr-Labs/d-inference #1574; a fix, #1591, was still open on Oct 26, 2026). */
export const QWEN_WRITES_NOTE =
  'Qwen writes far more to your SSD than Gemma: up to 3 to 4 GB for one long request.';

export const isQwen = (id: string | null | undefined): boolean =>
  typeof id === 'string' && /qwen/i.test(id);

/** The note when any of `ids` is Qwen. */
export const writesNote = (ids: readonly (string | null | undefined)[]) =>
  ids.some(isQwen) ? QWEN_WRITES_NOTE : null;
