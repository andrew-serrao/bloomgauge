// BloomGauge sets up Darkbloom (native/darkbloom_setup.py): the one consent. What setup will
// do comes from GET /api/darkbloom-setup/consent, read once the screen shows, and the one
// button ("Agree and set up") POSTs exactly what was shown: the model, the release hash and
// the ticked keep-earning lines. Andrew (Sep 30): no Terminal, no decisions (the model is
// already chosen; "Change" is optional), one approval.

export const agreeAndSetUp = 'Agree and set up';
export const SETUP_ACTION = 'darkbloom-setup';
export const TERMS_LABEL = 'Darkbloom’s Terms of Service';
export const SIGNER = 'Eigen Labs';

export type ConsentModel = {
  id: string;
  name: string;
  sizeGB: number;
  totalBytes: number;
  downloaded: boolean;
  recommended: boolean;
};
export type ConsentRelease = {
  version: string;
  url: string;
  bundleHash: string;
  team: string;
  identifier: string;
};
export type ConsentNeeds = {
  install: boolean;
  signin: boolean;
  download: boolean;
  start: boolean;
};
export type ConsentEstimates = {
  install: number;
  signin: number;
  start: number;
  approval: number;
  attendedSeconds: number;
  rateBytesPerSecond: number;
};
export type DarkbloomConsent = {
  mode:
    | 'full'
    | 'start-only'
    | 'continue'
    | 'keep-earning'
    | 'leave-alone'
    | 'checking';
  needs: ConsentNeeds;
  release: ConsentRelease | null;
  releaseError: string | null;
  models: ConsentModel[];
  /** The default (recommended) model id, or null when no model is needed. */
  model: string | null;
  catalogError: string | null;
  termsUrl: string;
  installPath: string;
  choices: { manager: boolean; keepLoaded: boolean };
  available: { manager: boolean; keepLoaded: boolean };
  estimates: ConsentEstimates;
  disk: { ok: boolean; freeGB: number | null };
};

const MODES = [
  'full',
  'start-only',
  'continue',
  'keep-earning',
  'leave-alone',
  'checking',
] as const;
/** Same shape as the collector's MODEL_ID (the id goes back to it, never into a shell). */
const MODEL_ID =
  /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}(?:\/[A-Za-z0-9][A-Za-z0-9._-]{0,127})?$/;
const HASH = /^[0-9a-f]{64}$/;
const TEAM = /^[A-Z0-9]{10}$/;
const TEXT = /^[^<>\u0000-\u001f]{1,300}$/;

type Record_ = Record<string, unknown>;
const record = (v: unknown): v is Record_ =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const num = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown): string | null =>
  typeof v === 'string' && TEXT.test(v) ? v : null;

/** Only https addresses on Darkbloom's own hosts are shown or opened. */
export function darkbloomAddress(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 512) return null;
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    return url.protocol === 'https:' &&
      !url.username &&
      !url.password &&
      (host === 'darkbloom.dev' || host.endsWith('.darkbloom.dev'))
      ? value
      : null;
  } catch {
    return null;
  }
}

/** The release's download host may be Darkbloom's CDN: any https address, shown as text. */
function httpsText(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 512) return null;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password
      ? value
      : null;
  } catch {
    return null;
  }
}

function readModelRow(v: unknown): ConsentModel | null {
  if (
    !record(v) ||
    typeof v.id !== 'string' ||
    !MODEL_ID.test(v.id) ||
    !num(v.sizeGB) ||
    v.sizeGB <= 0 ||
    !num(v.totalBytes) ||
    v.totalBytes <= 0 ||
    typeof v.downloaded !== 'boolean' ||
    typeof v.recommended !== 'boolean'
  )
    return null;
  return {
    id: v.id,
    name: text(v.name)?.slice(0, 80) || v.id,
    sizeGB: v.sizeGB,
    totalBytes: v.totalBytes,
    downloaded: v.downloaded,
    recommended: v.recommended,
  };
}

function readRelease(v: unknown): ConsentRelease | null {
  if (!record(v)) return null;
  const url = httpsText(v.url);
  if (
    !url ||
    typeof v.version !== 'string' ||
    !/^\d{1,4}\.\d{1,4}\.\d{1,6}(?:[-+.][0-9A-Za-z.-]{1,32})?$/.test(
      v.version,
    ) ||
    typeof v.bundleHash !== 'string' ||
    !HASH.test(v.bundleHash) ||
    typeof v.team !== 'string' ||
    !TEAM.test(v.team)
  )
    return null;
  return {
    version: v.version,
    url,
    bundleHash: v.bundleHash,
    team: v.team,
    identifier:
      typeof v.identifier === 'string' &&
      /^[a-z0-9.-]{3,80}$/.test(v.identifier)
        ? v.identifier
        : '',
  };
}

/** GET /api/darkbloom-setup/consent, checked before anything is shown. */
export function readConsent(value: unknown): DarkbloomConsent | null {
  if (!record(value)) return null;
  const v = value;
  const needs = v.needs;
  const est = v.estimates;
  const choices = v.choices;
  const available = v.available;
  const req = record(v.requirements) ? v.requirements : {};
  const disk = record(req.disk) ? req.disk : {};
  if (
    !MODES.includes(v.mode as (typeof MODES)[number]) ||
    !record(needs) ||
    !record(est) ||
    !record(choices) ||
    !record(available) ||
    !Array.isArray(v.models)
  )
    return null;
  const flags = ['install', 'signin', 'download', 'start'] as const;
  const n = Object.fromEntries(
    flags.map((k) => [k, needs[k] === true]),
  ) as ConsentNeeds;
  const models = v.models
    .map(readModelRow)
    .filter((m): m is ConsentModel => !!m)
    .slice(0, 40);
  const seconds = (k: string) => (num(est[k]) && est[k] >= 0 ? est[k] : 0);
  const terms = darkbloomAddress(v.termsUrl);
  return {
    mode: v.mode as DarkbloomConsent['mode'],
    needs: n,
    release: readRelease(v.release),
    releaseError: text(v.releaseError),
    models,
    model:
      typeof v.model === 'string' && models.some((m) => m.id === v.model)
        ? v.model
        : null,
    catalogError: text(v.catalogError),
    termsUrl: terms || 'https://darkbloom.dev/terms.html',
    installPath:
      v.installPath === '~/.darkbloom' ? v.installPath : '~/.darkbloom',
    choices: {
      manager: choices.manager === true,
      keepLoaded: choices.keepLoaded === true,
    },
    available: {
      manager: available.manager === true,
      keepLoaded: available.keepLoaded === true,
    },
    estimates: {
      install: seconds('install'),
      signin: seconds('signin'),
      start: seconds('start'),
      approval: seconds('approval'),
      attendedSeconds: seconds('attendedSeconds'),
      rateBytesPerSecond:
        num(est.rateBytesPerSecond) && est.rateBytesPerSecond > 0
          ? est.rateBytesPerSecond
          : 12.5e6,
    },
    disk: {
      ok: disk.ok !== false,
      freeGB: num(disk.freeGB) ? disk.freeGB : null,
    },
  };
}

/** Setup does the work (a Mac without a running Darkbloom); otherwise the screen keeps its
 * "Agree and open dashboard". */
export const setsUpDarkbloom = (consent: DarkbloomConsent | null) =>
  !!consent &&
  (consent.mode === 'full' ||
    consent.mode === 'start-only' ||
    consent.mode === 'continue');

/** "about 2 min", "about 25 min", "about 1 h 10 min". */
export function about(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return 'under a minute';
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `about ${minutes} min`;
  const hours = Math.floor(minutes / 60),
    rest = Math.round((minutes % 60) / 5) * 5;
  return rest ? `about ${hours} h ${rest} min` : `about ${hours} h`;
}

export const gb = (value: number) =>
  `${value >= 100 ? Math.round(value) : Math.round(value * 10) / 10} GB`;

/** The chosen model's row (the default unless changed). */
export function chosenModel(
  consent: DarkbloomConsent,
  id: string | null,
): ConsentModel | null {
  return (
    consent.models.find((m) => m.id === (id ?? consent.model)) ??
    consent.models.find((m) => m.recommended) ??
    null
  );
}

export type ConsentLine = {
  id: 'install' | 'signin' | 'model' | 'start';
  text: string;
};

/** The numbered list: what BloomGauge will do, only the steps this Mac still needs. */
export function consentLines(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
): ConsentLine[] {
  const lines: ConsentLine[] = [];
  if (consent.needs.install)
    lines.push({
      id: 'install',
      text: consent.release
        ? `Download Darkbloom ${consent.release.version} from Darkbloom (api.darkbloom.dev) and check it is signed by ${SIGNER} and notarized by Apple.`
        : `Finish installing Darkbloom, after checking it is signed by ${SIGNER} and notarized by Apple.`,
    });
  if (consent.needs.signin)
    lines.push({
      id: 'signin',
      text: 'Open your browser so you can sign in to Darkbloom and approve this Mac. BloomGauge never sees your password.',
    });
  if (model && (consent.needs.download || consent.needs.start))
    lines.push({
      id: 'model',
      text: model.downloaded
        ? `Use ${model.name}, already on this Mac.`
        : `Download ${model.name} (${gb(model.sizeGB)}).`,
    });
  if (consent.needs.start)
    lines.push({
      id: 'start',
      text: 'Start serving, which means you accept',
    });
  return lines;
}

/** The wait before the browser opens: the verified install comes first. */
export const browserOpens = (seconds: number) =>
  `Your browser opens in ${about(seconds)}, once Darkbloom is verified.`;

/** Your part and the whole wait: sign-in and download run at the same time. */
export function consentTiming(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
): string {
  const e = consent.estimates;
  const download =
    model && !model.downloaded && consent.needs.download
      ? model.totalBytes / e.rateBytesPerSecond
      : 0;
  const total =
    (consent.needs.install ? e.install : 0) +
    Math.max(consent.needs.signin ? e.signin : 0, download) +
    (consent.needs.start ? e.start + e.approval : 0);
  const minutes = `${Math.max(1, Math.round(e.attendedSeconds / 60))} minutes`;
  // BK Onboarding (Sep 30): nothing visible happens while the install is verified, so say so.
  const wait =
    consent.needs.install && consent.needs.signin
      ? `${browserOpens(e.install)} `
      : '';
  const yours = consent.needs.signin
    ? `${wait}About ${minutes} of your time${wait ? ' after that' : ''}, to sign in.`
    : 'Nothing else to do.';
  const rest =
    download > 0
      ? ` Earning in ${about(total)}: the download runs while you sign in, and you can close the window.`
      : total > 0
        ? ` Earning in ${about(total)}.`
        : '';
  return yours + rest;
}

/** Why "Agree and set up" can't run yet (null: it can). */
export function consentBlocker(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
): string | null {
  if (!setsUpDarkbloom(consent)) return null;
  if (consent.needs.install && !consent.release && consent.releaseError)
    return consent.releaseError;
  if ((consent.needs.download || consent.needs.start) && !model)
    return (
      consent.catalogError ||
      'No Darkbloom model fits this Mac right now. BloomGauge checks again by itself.'
    );
  const need = diskShortfall(consent, model);
  if (model && need != null && consent.disk.freeGB != null)
    return `Free up disk space first: ${model.name} needs ${gb(need)} and this Mac has ${gb(consent.disk.freeGB)} free. BloomGauge checks again by itself.`;
  return null;
}

/** The space (GB, with Darkbloom's 5 GB margin) the chosen model needs when this Mac doesn't
 * have it free; null when it fits, is downloaded already or the free space is unknown. Also
 * the setup screen's disk check for the anonymous setup counts (setup-counts.ts). */
export function diskShortfall(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
): number | null {
  if (!model || model.downloaded || consent.disk.freeGB == null) return null;
  const need = Math.round((model.sizeGB + 5) * 10) / 10;
  return consent.disk.freeGB < need ? need : null;
}

export type AgreeTicks = {
  openAtLogin: boolean;
  manager: boolean;
  keepLoaded: boolean;
  notifications: boolean;
};

/** POST /api/darkbloom-setup's agree: exactly what the screen showed. */
export function agreeRequest(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
  ticks: AgreeTicks,
  requestId: string,
) {
  return {
    action: 'agree' as const,
    requestId,
    model:
      consent.needs.download || consent.needs.start
        ? (model?.id ?? null)
        : null,
    release: consent.release?.bundleHash ?? null,
    choices: {
      openAtLogin: ticks.openAtLogin,
      manager: consent.available.manager && ticks.manager,
      keepLoaded: consent.available.keepLoaded && ticks.keepLoaded,
      notifications: ticks.notifications,
    },
  };
}

/** The consent's Details: where it comes from and how it's checked. */
export function consentDetails(
  consent: DarkbloomConsent,
): { label: string; value: string }[] {
  const r = consent.release;
  if (!r) return [];
  return [
    { label: 'Download address', value: r.url },
    { label: 'SHA-256', value: r.bundleHash },
    {
      label: 'Signed by',
      value: `${SIGNER} (Apple team ${r.team})${r.identifier ? `, ${r.identifier}` : ''}`,
    },
  ];
}

export const installNote = (consent: DarkbloomConsent) =>
  consent.needs.install
    ? `Darkbloom goes in your home folder (${consent.installPath}). No administrator password is needed. You can remove it any time in More → This Mac.`
    : 'You can remove Darkbloom any time in More → This Mac.';

/** POSTs to the setup routes: the window's cookie, and the route's own action header. */
export async function postSetup(
  path: '/api/darkbloom-setup' | '/api/darkbloom-setup/remove',
  body: unknown,
  fetcher: typeof fetch = fetch,
): Promise<unknown> {
  const response = await fetcher(path, {
    method: 'POST',
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action':
        path === '/api/darkbloom-setup' ? SETUP_ACTION : 'darkbloom-remove',
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  let result: unknown = null;
  try {
    result = await response.json();
  } catch {
    /* No body. */
  }
  if (!response.ok) {
    const error =
      record(result) && typeof result.error === 'string'
        ? result.error
        : 'BloomGauge couldn’t start setup. Try again.';
    throw Error(error);
  }
  return result;
}
