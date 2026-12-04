// A stand-in class for a Mac whose own hardware class has no public data yet (user JMe, Oct 2).
// The same rule as native/similar_class.py (read its docstring), line for line; both run the
// shared cases in native/similar_class_cases.json. BK Strategy Lab's rule (Oct 2, leave-one-class-
// out on 21 classes: same best model in 20/21, levels off ~x1.7):
//   1. same tier and memory, nearest generation;
//   2. else the same chip, nearest memory (that fits the model);
//   3. else the neighbouring tier of the same generation, nearest memory;
//   ties: nearest memory bandwidth.
// Never across <= 36 / >= 48 GB, Ultra / non-Ultra, M1-M2 / M3+ (while a same-side class exists);
// no stand-in for (or from) <= 24 GB Macs; Qwen3.8 only M5 to M5. Shown $/h are scaled by memory bandwidth
// (this Mac's / the stand-in's) and given as a x0.6-1.7 range.

export const HAS_DATA_WINDOWS = 50;
export const RANGE_LOW = 0.6;
export const RANGE_HIGH = 1.7;
export const NO_STAND_IN_MAX_GB = 24;
export const SMALL_MAX_GB = 36;
export const GEMMA = 'gemma-4-26b-qat-4bit';
export const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const TIERS = ['', 'Pro', 'Max', 'Ultra'];
const CLASS = /^M(\d{1,2})(?: (Pro|Max|Ultra))?\|(\d+)$/;
/** GB/s: Darkbloom's public /v1/stats memory_bandwidth_gbs per class (similar_class.py). */
export const BANDWIDTH_GBS: Record<string, number> = {
  M1: 68.25,
  'M1 Pro': 200,
  'M1 Max': 400,
  'M1 Ultra': 800,
  M2: 100,
  'M2 Pro': 200,
  'M2 Max': 400,
  'M2 Ultra': 800,
  M3: 100,
  'M3 Pro': 150,
  'M3 Max': 400,
  'M3 Ultra': 819,
  M4: 120,
  'M4 Pro': 273,
  'M4 Max': 546,
  M5: 153,
  'M5 Pro': 307,
  'M5 Max': 614,
  'M5 Ultra': 1200,
  M6: 153,
};
export const BANDWIDTH_BY_CLASS: Record<string, number> = {
  'M3 Max|36': 300,
  'M3 Max|96': 300,
  'M4 Max|36': 410,
  'M5 Max|36': 460,
};

export type ClassParts = {
  cell: string;
  chip: string;
  gen: number;
  tier: string;
  gb: number;
};
export type StandIn = {
  /** The class whose figures are shown. */
  cell: string;
  /** This Mac's class, which has no data yet. */
  for: string;
  step: number;
  /** This Mac's bandwidth / the stand-in's: the factor its $ figures are scaled by. */
  ratio: number;
  low: number;
  high: number;
};
export type ClassModels = Record<
  string,
  { windows?: number | null; usdPerHour?: number | null }
>;
export type Rule = (
  mac: ClassParts,
  candidates: ClassParts[],
  needGB?: number | null,
) => [ClassParts, number] | null;

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

export function parse(cell: unknown): ClassParts | null {
  const m = typeof cell === 'string' ? CLASS.exec(cell) : null;
  if (!m || !(Number(m[3]) > 0)) return null;
  return {
    cell: cell as string,
    chip: (cell as string).slice(0, (cell as string).lastIndexOf('|')),
    gen: Number(m[1]),
    tier: m[2] ?? '',
    gb: Number(m[3]),
  };
}

/** 'M5 Max|64' → 'M5 Max 64 GB'. */
export function cellName(cell: string | null | undefined) {
  const s = cell ?? '';
  const i = s.lastIndexOf('|');
  if (i < 0) return s;
  const memory = s.slice(i + 1);
  return /^\d+$/.test(memory) ? `${s.slice(0, i)} ${memory} GB` : s.slice(0, i);
}

export function bandwidth(cell: string): number | null {
  const c = parse(cell);
  if (!c) return null;
  return BANDWIDTH_BY_CLASS[c.cell] ?? BANDWIDTH_GBS[c.chip] ?? null;
}

export function ratio(cell: string, standIn: string) {
  const a = bandwidth(cell),
    b = bandwidth(standIn);
  return a != null && b != null && a > 0 && b > 0 ? a / b : 1;
}

const small = (c: ClassParts) => c.gb <= SMALL_MAX_GB;
const old = (c: ClassParts) => c.gen <= 2;

export function allowed(mac: ClassParts, candidates: ClassParts[]) {
  let out = candidates.filter(
    (o) =>
      o.cell !== mac.cell &&
      o.gb > NO_STAND_IN_MAX_GB &&
      small(o) === small(mac) &&
      (o.tier === 'Ultra') === (mac.tier === 'Ultra'),
  );
  if (out.some((o) => old(o) === old(mac)))
    out = out.filter((o) => old(o) === old(mac));
  return out;
}

const bwDistance = (mac: ClassParts, o: ClassParts) => {
  const a = bandwidth(mac.cell),
    b = bandwidth(o.cell);
  return a != null && b != null && a > 0 && b > 0
    ? Math.abs(Math.log(b / a))
    : Infinity;
};
const memDistance = (mac: ClassParts, o: ClassParts) =>
  Math.abs(Math.log(o.gb / mac.gb));

export const strategyLab: Rule = (mac, candidates, needGB = null) => {
  const pick = (group: ClassParts[], distance: (o: ClassParts) => number) => {
    let best: ClassParts | null = null;
    let key: [number, number, number, string] | null = null;
    for (const o of group) {
      const k: [number, number, number, string] = [
        distance(o),
        bwDistance(mac, o),
        -o.gen,
        o.cell,
      ];
      if (
        !key ||
        k[0] < key[0] ||
        (k[0] === key[0] &&
          (k[1] < key[1] ||
            (k[1] === key[1] &&
              (k[2] < key[2] || (k[2] === key[2] && k[3] < key[3])))))
      ) {
        best = o;
        key = k;
      }
    }
    return best;
  };
  const fits = candidates.filter((o) => !finite(needGB) || o.gb >= needGB);
  const steps: [ClassParts[], (o: ClassParts) => number][] = [
    [
      candidates.filter((o) => o.tier === mac.tier && o.gb === mac.gb),
      (o) => Math.abs(o.gen - mac.gen),
    ],
    [
      fits.filter((o) => o.tier === mac.tier && o.gen === mac.gen),
      (o) => memDistance(mac, o),
    ],
    [
      fits.filter(
        (o) =>
          o.gen === mac.gen &&
          Math.abs(TIERS.indexOf(o.tier) - TIERS.indexOf(mac.tier)) === 1,
      ),
      (o) => memDistance(mac, o),
    ],
  ];
  for (let i = 0; i < steps.length; i++) {
    const found = pick(...steps[i]);
    if (found) return [found, i + 1];
  }
  return null;
};

/** Swap here (and in similar_class.py) for another validated rule. */
export const RULE: Rule = strategyLab;

export function choose(
  cell: string | null | undefined,
  candidates: Iterable<string>,
  needGB: number | null = null,
  rule: Rule = RULE,
): StandIn | null {
  const mac = parse(cell);
  if (!mac || mac.gb <= NO_STAND_IN_MAX_GB) return null;
  const pool = allowed(
    mac,
    [...candidates].map(parse).filter((c): c is ClassParts => c != null),
  );
  const found = pool.length ? rule(mac, pool, needGB) : null;
  if (!found) return null;
  const [other, step] = found;
  return {
    cell: other.cell,
    for: mac.cell,
    step,
    ratio: Math.round(ratio(mac.cell, other.cell) * 1e4) / 1e4,
    low: RANGE_LOW,
    high: RANGE_HIGH,
  };
}

export function modelOk(
  model: string,
  cell: string | null | undefined,
  standIn: string,
) {
  if (model !== QWEN38) return true;
  const a = parse(cell),
    b = parse(standIn);
  return !!a && !!b && a.gen === 5 && b.gen === 5;
}

/** Ten-minute windows behind one class × model (0 when unknown). */
export const windowsOf = (
  models: ClassModels | null | undefined,
  model: string,
) => {
  const w = models?.[model]?.windows;
  return finite(w) ? w : 0;
};

/** The models of a class with data (≥ HAS_DATA_WINDOWS windows), sorted. */
export const dataModels = (models: ClassModels | null | undefined) =>
  Object.keys(models ?? {})
    .filter((m) => windowsOf(models, m) >= HAS_DATA_WINDOWS)
    .sort();

/** The class's best model: highest $/h (then most windows) among dataModels, or null. */
export function bestModel(models: ClassModels | null | undefined) {
  const usd = (m: string) => {
    const u = models?.[m]?.usdPerHour;
    return finite(u) ? u : -Infinity;
  };
  let best: string | null = null;
  for (const m of dataModels(models))
    if (
      best === null ||
      usd(m) > usd(best) ||
      (usd(m) === usd(best) &&
        (windowsOf(models, m) > windowsOf(models, best) ||
          (windowsOf(models, m) === windowsOf(models, best) && m > best)))
    )
      best = m;
  return best;
}

/** A class has data once one model has HAS_DATA_WINDOWS windows. */
export const hasData = (models: ClassModels | null | undefined) =>
  bestModel(models) !== null;

/** "Estimated from M5 Max 64 GB Macs (no public data yet for M5 Max 128 GB)". */
export const standInLabel = (s: { cell: string; for: string }) =>
  `Estimated from ${cellName(s.cell)} Macs (no public data yet for ${cellName(s.for)})`;

/** "about $0.05–0.14" for a scaled stand-in figure (money formats one amount, "$0.05"). */
export function rangeText(usd: number, money: (usd: number) => string) {
  const low = money(usd * RANGE_LOW),
    high = money(usd * RANGE_HIGH);
  return `about ${low}–${low.startsWith('$') ? high.replace(/^\$/, '') : high}`;
}

/** A server's stand-in object, read defensively (network view, Manager home). */
export function readStandIn(v: unknown): StandIn | null {
  if (!v || typeof v !== 'object') return null;
  const s = v as Record<string, unknown>;
  if (!parse(s.cell) || !parse(s.for)) return null;
  return {
    cell: s.cell as string,
    for: s.for as string,
    step: finite(s.step) ? s.step : 0,
    ratio: finite(s.ratio) && s.ratio > 0 ? s.ratio : 1,
    low: finite(s.low) && s.low > 0 ? s.low : RANGE_LOW,
    high: finite(s.high) && s.high > 0 ? s.high : RANGE_HIGH,
  };
}
