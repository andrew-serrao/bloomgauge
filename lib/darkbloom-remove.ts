// More → This Mac → "Remove Darkbloom from this Mac…" (native/darkbloom_setup.py §9).
// GET /api/darkbloom-setup/remove lists what goes to the Trash; the confirmation shows it,
// with each downloaded model as its own tick box (unticked) and its size. Nothing is
// deleted: Darkbloom is stopped, signed out, and its files are moved to the Trash.

export type RemovalModel = {
  /** The Hugging Face cache folder (what Remove sends back). */
  name: string;
  /** Darkbloom's display name ("Gemma 4 26B"), else the folder as a model id. */
  label: string;
  /** The model id in small type under the name, when a display name leads. */
  id: string | null;
  bytes: number;
};
export type RemovalView = {
  installed: 'absent' | 'verified' | 'unverified' | 'checking' | 'unlinked';
  running: boolean;
  linked: boolean;
  /** Paths as the person reads them ("~/.darkbloom"). */
  trash: string[];
  models: RemovalModel[];
  last: {
    status: 'done' | 'failed' | 'stopped';
    notes: string[];
    at: number;
  } | null;
};

const INSTALLED = ['absent', 'verified', 'unverified', 'checking', 'unlinked'];
/** One Hugging Face cache folder (darkbloom_setup.MODEL_FOLDER). */
const FOLDER = /^models--[A-Za-z0-9][A-Za-z0-9._-]*$/;
const PATH = /^~\/[^<>\u0000-\u001f]{1,200}$/;

type R = Record<string, unknown>;
const record = (v: unknown): v is R =>
  !!v && typeof v === 'object' && !Array.isArray(v);

/** "models--mlx-community--gemma-4-26b" -> "mlx-community/gemma-4-26b". */
export const folderLabel = (name: string) =>
  name
    .replace(/^models--/, '')
    .split('--')
    .join('/');

export function readRemoval(value: unknown): RemovalView | null {
  if (
    !record(value) ||
    !INSTALLED.includes(value.installed as string) ||
    !Array.isArray(value.trash) ||
    !Array.isArray(value.models)
  )
    return null;
  const last = record(value.last) ? value.last : null;
  return {
    installed: value.installed as RemovalView['installed'],
    running: value.running === true,
    linked: value.linked === true,
    trash: value.trash
      .filter((p): p is string => typeof p === 'string' && PATH.test(p))
      .slice(0, 8),
    models: value.models
      .filter(
        (
          m,
        ): m is {
          name: string;
          bytes: number;
          displayName?: unknown;
          model?: unknown;
        } =>
          record(m) &&
          typeof m.name === 'string' &&
          FOLDER.test(m.name) &&
          typeof m.bytes === 'number' &&
          Number.isFinite(m.bytes) &&
          m.bytes >= 0,
      )
      .slice(0, 64)
      .map((m) => {
        const display =
          typeof m.displayName === 'string' &&
          /^[^<>\u0000-\u001f]{1,80}$/.test(m.displayName)
            ? m.displayName
            : null;
        const id =
          typeof m.model === 'string' &&
          /^[A-Za-z0-9][A-Za-z0-9._\/-]{0,200}$/.test(m.model)
            ? m.model
            : folderLabel(m.name);
        return {
          name: m.name,
          label: display ?? id,
          id: display ? id : null,
          bytes: m.bytes,
        };
      }),
    last:
      last && ['done', 'failed', 'stopped'].includes(last.status as string)
        ? {
            status: last.status as 'done' | 'failed' | 'stopped',
            notes: Array.isArray(last.notes)
              ? last.notes
                  .filter((n): n is string => typeof n === 'string')
                  .map((n) => n.slice(0, 300))
                  .slice(0, 6)
              : [],
            at: typeof last.at === 'number' ? last.at : 0,
          }
        : null,
  };
}

/** "15.6 GB", "812 MB". */
export function size(bytes: number): string {
  if (bytes >= 1e9) return `${Math.round(bytes / 1e8) / 10} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
  return 'under 1 MB';
}

/** What each Trash item is, in plain words. */
export function trashLabel(path: string): string {
  if (path === '~/.darkbloom')
    return 'Darkbloom itself, its login and its settings';
  if (path.endsWith('io.darkbloom.provider.plist'))
    return 'Darkbloom’s background service';
  if (path.endsWith('io.darkbloom.watchdog.plist'))
    return 'Darkbloom’s watchdog, which restarts the service';
  return path;
}

/** The confirmation's lines: what happens, in order. */
export function removalSteps(view: RemovalView): string[] {
  const steps: string[] = [];
  if (view.installed === 'verified' && (view.running || view.linked))
    steps.push(
      'Stops Darkbloom (it finishes the request it is serving first) and signs this Mac out of your Darkbloom account.',
    );
  else if (view.installed === 'unverified')
    steps.push(
      'This Darkbloom isn’t signed the way BloomGauge expects, so BloomGauge doesn’t run it; it only moves its files.',
    );
  steps.push(
    'Moves these to the Trash. Nothing is deleted; you can put them back from the Trash.',
  );
  return steps;
}

export const removeRequest = (requestId: string, models: string[]) => ({
  action: 'remove' as const,
  requestId,
  confirm: true as const,
  models: [...new Set(models)].sort(),
});

/** The chosen models' total, for the button line. */
export const chosenBytes = (view: RemovalView, chosen: ReadonlySet<string>) =>
  view.models
    .filter((m) => chosen.has(m.name))
    .reduce((sum, m) => sum + m.bytes, 0);

export function lastRemoval(view: RemovalView): string | null {
  const last = view.last;
  if (!last) return null;
  if (last.status === 'done')
    return 'Darkbloom was moved to the Trash. Empty the Trash to free the space.';
  if (last.status === 'stopped') return 'Removing Darkbloom was stopped.';
  return `Removing Darkbloom didn’t finish.${last.notes.length ? ' ' + last.notes.join(' ') : ''}`;
}
