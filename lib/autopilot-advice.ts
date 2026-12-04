// Darkbloom Autopilot: which downloaded models pay on this Mac (GET /api/autopilot/advice,
// native/autopilot_advice.py). Information only (Andrew, Oct 1): Autopilot can choose any
// downloaded model and Darkbloom 0.9.16 can't limit that list short of deleting a model, which
// BloomGauge never does (re-downloading kills spike chasing). Each row is a plain fact from this
// Mac's own pay, then Darkbloom's own advice, then Macs like it, else "No data yet".

export type AdviceVerdict =
  | 'home'
  | 'pays'
  | 'unknown'
  | 'rarely'
  | 'download'
  | 'not-offered';
export type AdviceEvidence =
  | 'home'
  | 'own'
  | 'class'
  | 'similar'
  | 'generic'
  | 'none'
  | 'darkbloom'
  | 'catalog';
export type AdviceRow = {
  model: string;
  name: string;
  downloaded: boolean;
  sizeGB: number | null;
  /** home, pays, unknown (no data yet), rarely; download: not on this Mac, pays on Macs like
   * it; not-offered: on this Mac, but Autopilot doesn't offer it. */
  verdict: AdviceVerdict;
  evidence: AdviceEvidence;
  /** One plain sentence ("Rarely pays on this Mac"). */
  fact: string;
  /** The numbers and whose pay they are, or null. */
  detail: string | null;
};
export type AdviceView = {
  enrolled: boolean;
  phase: string | null;
  /** Not in Autopilot: the same facts, compact, under "If you join Darkbloom Autopilot". */
  preview: boolean;
  /** Enrolled, or a macOS 27 Mac that could join. */
  eligible: boolean;
  version: string | null;
  rows: AdviceRow[];
  sharingNote: string | null;
  limitNote: string;
};

export const ADVICE_PATH = '/api/autopilot/advice';
/** Darkbloom 0.9.17: while Autopilot is testing, the Mac serves only its startup selection; every
 * downloaded model is only Autopilot's planning inventory. */
export const LIMIT_NOTE =
  'While Autopilot is testing, your Mac serves only the models you chose. When Darkbloom turns Autopilot on, it can choose from any model you’ve downloaded; these are the ones that pay on this Mac.';

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const text = (v: unknown) => (typeof v === 'string' && v.trim() ? v : null);
const VERDICTS: AdviceVerdict[] = [
  'home',
  'pays',
  'unknown',
  'rarely',
  'download',
  'not-offered',
];
const EVIDENCE: AdviceEvidence[] = [
  'home',
  'own',
  'class',
  'similar',
  'generic',
  'none',
  'darkbloom',
  'catalog',
];

function readRow(r: unknown): AdviceRow | null {
  if (!record(r)) return null;
  const model = text(r.model);
  const verdict = VERDICTS.find((v) => v === r.verdict);
  const fact = text(r.fact);
  if (!model || !verdict || !fact) return null;
  const size = r.sizeGB;
  return {
    model,
    name: text(r.name) ?? model,
    downloaded: r.downloaded === true,
    sizeGB:
      typeof size === 'number' && Number.isFinite(size) && size >= 0
        ? size
        : null,
    verdict,
    evidence: EVIDENCE.find((e) => e === r.evidence) ?? 'none',
    fact,
    detail: text(r.detail),
  };
}

/** The facts read defensively; null when it isn't them (an older backend, an error page). */
export function readAdvice(value: unknown): AdviceView | null {
  if (!record(value) || !Array.isArray(value.rows)) return null;
  return {
    enrolled: value.enrolled === true,
    phase: text(value.phase),
    preview: value.preview === true,
    eligible: value.eligible === true,
    version: text(value.version),
    rows: value.rows.map(readRow).filter((r): r is AdviceRow => r !== null),
    sharingNote: text(value.sharingNote),
    limitNote: text(value.limitNote) ?? LIMIT_NOTE,
  };
}

const HERE: AdviceVerdict[] = ['home', 'pays', 'unknown', 'rarely'];

export function adviceGroups(view: AdviceView) {
  return {
    /** Downloaded models Autopilot can choose, in the collector's order. */
    here: view.rows.filter((r) => HERE.includes(r.verdict)),
    download: view.rows.filter((r) => r.verdict === 'download'),
    notOffered: view.rows.filter((r) => r.verdict === 'not-offered'),
  };
}

/** Whether to show anything: models Autopilot can choose, on an enrolled Mac or (as a preview)
 * a macOS 27 Mac that could join. */
export function showAdvice(view: AdviceView | null): view is AdviceView {
  if (!view || !adviceGroups(view).here.length) return false;
  return view.enrolled || (view.preview && view.eligible);
}

/** The line above the rows (the preview's heading already says "If you join"). */
export function adviceIntro(view: AdviceView) {
  return view.enrolled
    ? 'Darkbloom Autopilot manages models by demand, not pay. What each model on this Mac pays:'
    : 'It manages models by demand, not pay, from every model you’ve downloaded.';
}

/** "Rarely pays on this Mac (19 h never reached Gemma’s rate; …)." */
export function factLine(row: AdviceRow) {
  const fact = row.fact.replace(/\.$/, '');
  return row.detail ? `${fact} (${row.detail}).` : `${fact}.`;
}

/** The compact "If you join" line: names only. */
export function previewLine(view: AdviceView) {
  const { here } = adviceGroups(view);
  const names = (verdicts: AdviceVerdict[]) =>
    here
      .filter((r) => verdicts.includes(r.verdict))
      .map((r) => r.name)
      .join(', ');
  const home = names(['home']);
  const pays = names(['pays']);
  const unknown = names(['unknown']);
  const rarely = names(['rarely']);
  return [
    home ? `Runs here: ${home}.` : '',
    pays ? `Pays here: ${pays}.` : '',
    unknown ? `No data yet: ${unknown}.` : '',
    rarely ? `Rarely pays here: ${rarely}.` : '',
  ]
    .filter(Boolean)
    .join(' ');
}

/** "Autopilot doesn’t offer qwen3-vl-30b (not in Darkbloom’s catalog)." */
export function notOfferedLine(view: AdviceView) {
  const rows = adviceGroups(view).notOffered;
  if (!rows.length) return '';
  return `Autopilot doesn’t offer ${rows
    .map((r) => (r.detail ? `${r.name} (${r.detail})` : r.name))
    .join(', ')}.`;
}
