// Anonymous setup counts (native/setup_counts.py; Andrew, Sep 30 2026: "Agreed on all").
// A new install's setup screen has one more pre-ticked line, the last in "Keep this Mac
// earning" (BK Onboarding's placement: no box of its own, nothing more to decide). Nothing is
// sent before a press on that screen with it ticked; More → Settings → Privacy has the same
// switch (lib/privacy.ts words its line there). A Mac that finished setup on an earlier build
// never sends them: its Privacy row shows off, "New installs only".

export const SETUP_COUNTS_ACTION = 'setup-counts';

export const setupCountsCopy = {
  title: 'Send anonymous setup counts',
  /** The "What's sent" line (the SEO session's final copy, through BK Main). */
  detail:
    'A few one-time counts that show where setup gets stuck. No IDs, no Mac details. Off any time in More → Settings → Privacy.',
} as const;

export type SetupCountsView = {
  /** A new install (setup_counts.py): the line and the switch show. */
  available: boolean;
  on: boolean;
};

export function readSetupCounts(value: unknown): SetupCountsView | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.available !== 'boolean' || typeof v.on !== 'boolean')
    return null;
  return { available: v.available, on: v.available && v.on };
}

/** The setup screen's buttons, as setup_counts.py knows them. 'agree-setup' and 'agree' send
 * what is queued ('agree-setup' adds setup_agreed); 'update' and 'continue' do too while
 * FLUSH_ON_OTHER_PRIMARY is on, and add nothing. */
export type CountsButton = 'agree-setup' | 'agree' | 'update' | 'continue';

/** The main button: "Agree and set up", "Agree and open dashboard" on a Mac that can earn,
 * or "Continue": "Set up on macOS 26 anyway" below macOS 27, and the viewer path (a Mac
 * Darkbloom won't accept, such as one under 48 GB). */
export function mainButton({
  inApp,
  canEarn,
  primaryUpdate,
}: {
  inApp: boolean;
  canEarn: boolean;
  primaryUpdate: boolean;
}): CountsButton {
  if (primaryUpdate || !canEarn) return 'continue';
  return inApp ? 'agree-setup' : 'agree';
}

export type CheckReason = 'chip' | 'memory' | 'macos' | 'disk';
export type CheckResult = { passed: true } | { failed: CheckReason[] };

/** The setup screen's requirement checks as counts: passed only when every row is good
 * (Apple Silicon, 48 GB, macOS 27 or later) and the model fits on disk; otherwise the rows
 * that aren't (a macOS 26 warning counts as macos). null while anything is still being read
 * (`diskShort` null: the disk check isn't known yet). */
export function checkResult(
  rows: readonly { id: 'chip' | 'memory' | 'macos'; status: string }[],
  diskShort: boolean | null,
): CheckResult | null {
  if (
    !rows.length ||
    diskShort === null ||
    rows.some((r) => !['good', 'warn', 'bad'].includes(r.status))
  )
    return null;
  const failed: CheckReason[] = rows
    .filter((r) => r.status !== 'good')
    .map((r) => r.id);
  if (diskShort) failed.push('disk');
  return failed.length ? { failed } : { passed: true };
}

export type CountsBody =
  | { action: 'set'; on: boolean }
  | { action: 'press'; button: CountsButton; on: boolean }
  | ({ action: 'checks' } & CheckResult);

export type CountsReply = {
  view: SetupCountsView | null;
  /** The phone may only turn it off. */
  macOnly: boolean;
};

/** One change (best-effort: setup never waits on it, and a failure sends nothing). */
export async function sendSetupCounts(
  body: CountsBody,
  signal: AbortSignal = AbortSignal.timeout(8000),
): Promise<CountsReply> {
  try {
    const response = await fetch('/api/setup-counts', {
      method: 'POST',
      cache: 'no-store',
      signal,
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': SETUP_COUNTS_ACTION,
      },
      body: JSON.stringify(body),
    });
    const value: unknown = await response.json().catch(() => null);
    return {
      view: response.ok ? readSetupCounts(value) : null,
      macOnly:
        response.status === 403 &&
        !!value &&
        typeof value === 'object' &&
        (value as Record<string, unknown>).status === 'mac_only',
    };
  } catch {
    return { view: null, macOnly: false };
  }
}

export async function readSetupCountsView(
  signal: AbortSignal,
): Promise<SetupCountsView | null> {
  try {
    const response = await fetch('/api/setup-counts', {
      cache: 'no-store',
      signal,
    });
    return response.ok ? readSetupCounts(await response.json()) : null;
  } catch {
    return null;
  }
}
