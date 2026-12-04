/**
 * Autopilot floor today: does this Mac qualify? (`qualify` in GET /api/autopilot/earnings,
 * native/autopilot_qualify.py.)
 *
 * Darkbloom (Kydo, Slack, Oct 8; PR #1392): in Autopilot's first month a Mac earns at least 110%
 * of its 7-day pre-enrollment daily average on each UTC day it has macOS 27+, ≥90% uptime over
 * the whole UTC day, Autopilot on and 2+ models downloaded. Uptime is BloomGauge's own estimate.
 * App Attest (needed for base rewards) isn't checked: BloomGauge has no reliable reading of it.
 *
 * Copy rule (Andrew, Oct 8): label + number + at most one short line; the rest behind one ⓘ.
 * Parsing never throws: anything unexpected reads as null (nothing shown).
 */

export type QualifyKey = 'macos' | 'uptime' | 'autopilot' | 'models';
export type QualifyCheck = {
  key: QualifyKey;
  ok: boolean | null;
  value: string | number | boolean | null;
};
export type QualifyView = {
  checks: QualifyCheck[];
  qualifies: boolean | null;
  missing: QualifyKey[];
  utcDay: string | null;
  uptimeNeed: number;
  minModels: number;
  macosMajor: number;
};

const KEYS: readonly QualifyKey[] = ['macos', 'uptime', 'autopilot', 'models'];
const UPTIME_NEED = 0.9;
const MIN_MODELS = 2;
const MACOS_MAJOR = 27;

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const okValue = (v: unknown): v is boolean | null =>
  v === null || typeof v === 'boolean';

function valueOk(key: QualifyKey, v: unknown) {
  if (v === null) return true;
  switch (key) {
    case 'macos':
      return typeof v === 'string' && v.length <= 32;
    case 'uptime':
      return num(v) && v >= 0 && v <= 1;
    case 'autopilot':
      return typeof v === 'boolean';
    case 'models':
      return Number.isInteger(v) && (v as number) >= 0 && (v as number) < 10000;
  }
}

/** The reply's `qualify` (or null). Checks are kept in their fixed order; `qualifies` and
 * `missing` are worked out again from them so the text always agrees with the rows. */
export function readQualify(value: unknown): QualifyView | null {
  try {
    if (!record(value) || !Array.isArray(value.checks)) return null;
    const checks: QualifyCheck[] = [];
    for (const key of KEYS) {
      const found = value.checks.filter((c) => record(c) && c.key === key);
      if (found.length !== 1) return null;
      const c = found[0] as Record<string, unknown>;
      if (!okValue(c.ok) || !valueOk(key, c.value)) return null;
      checks.push({
        key,
        ok: c.ok,
        value: c.value as QualifyCheck['value'],
      });
    }
    const missing = checks.filter((c) => c.ok === false).map((c) => c.key);
    const qualifies = missing.length
      ? false
      : checks.some((c) => c.ok === null)
        ? null
        : true;
    const rule = (v: unknown, fallback: number) =>
      num(v) && v > 0 ? v : fallback;
    return {
      checks,
      qualifies,
      missing,
      utcDay:
        typeof value.utcDay === 'string' &&
        /^\d{4}-\d{2}-\d{2}$/.test(value.utcDay)
          ? value.utcDay
          : null,
      uptimeNeed: rule(value.uptimeNeed, UPTIME_NEED),
      minModels: rule(value.minModels, MIN_MODELS),
      macosMajor: rule(value.macosMajor, MACOS_MAJOR),
    };
  } catch {
    return null;
  }
}

/** The whole earnings reply → its `qualify`, or null. */
export const qualifyFromReply = (reply: unknown): QualifyView | null =>
  record(reply) ? readQualify(reply.qualify) : null;

const pct = (share: number) => `${Math.round(share * 100)}%`;

/** Short names for the headline's "missing …". */
function shortName(key: QualifyKey, q: QualifyView) {
  switch (key) {
    case 'macos':
      return `macOS ${q.macosMajor}`;
    case 'uptime':
      return `${pct(q.uptimeNeed)} uptime`;
    case 'autopilot':
      return 'Autopilot on';
    case 'models':
      return `${q.minModels}+ models`;
  }
}

export function qualifyHeadline(q: QualifyView) {
  if (q.qualifies === true) return 'You qualify so far';
  if (q.qualifies === false)
    return `Missing so far: ${q.missing.map((k) => shortName(k, q)).join(', ')}`;
  return 'Not known yet';
}

/** One row's label: "macOS 27", "Uptime 94% (need 90%)", "Autopilot on",
 * "2+ models downloaded (3)". */
export function checkLabel(c: QualifyCheck, q: QualifyView) {
  switch (c.key) {
    case 'macos':
      return typeof c.value === 'string' && c.ok === false
        ? `macOS ${q.macosMajor} (yours: ${c.value})`
        : `macOS ${q.macosMajor}`;
    case 'uptime':
      return typeof c.value === 'number'
        ? `Uptime ${pct(c.value)} (need ${pct(q.uptimeNeed)})`
        : `Uptime not known yet (need ${pct(q.uptimeNeed)})`;
    case 'autopilot':
      return 'Autopilot on';
    case 'models':
      return typeof c.value === 'number'
        ? `${q.minModels}+ models downloaded (${c.value})`
        : `${q.minModels}+ models downloaded`;
  }
}

/** A row's state in words (for screen readers and the mark's title). */
export const checkState = (c: QualifyCheck) =>
  c.ok === true ? 'met' : c.ok === false ? 'not met' : 'not known yet';

/** The ⓘ's text: Darkbloom's rules and how BloomGauge reads them. */
export function qualifyInfo(q: QualifyView) {
  return [
    `Darkbloom’s rules (Oct 8): during Autopilot’s first month, a Mac earns at least 110% of its daily average from the 7 days before it joined, on each UTC day it has macOS ${q.macosMajor} or later, at least ${pct(q.uptimeNeed)} uptime over the whole UTC day, Autopilot on and ${q.minModels} or more models downloaded. Darkbloom decides who qualifies.`,
    `Uptime is BloomGauge’s own estimate for today${q.utcDay ? ` (${q.utcDay}, UTC)` : ' (UTC)'}: the share of the day so far it saw this Mac ready to serve. Time it didn’t see, like sleep, counts as down.`,
    `Base rewards also need macOS ${q.macosMajor} and a current App Attest authorization, which BloomGauge can’t check.`,
  ];
}
