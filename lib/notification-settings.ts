// Notification settings (native/notify_settings.py, GET/POST /api/notifications): which
// alerts reach the Mac and the phone, the "earnings running high" threshold, quiet hours
// and amounts on the phone. Pure shaping and checks; the card is
// components/dashboard/notification-settings.tsx.
import { rate } from './optimizer-manager';

export const KINDS = [
  'earningsHigh',
  'switchConsidered',
  'modelSwitched',
  'problems',
  'demandSpike',
  'networkNews',
  'tinyRequests',
  'networkLow',
] as const;
export type Kind = (typeof KINDS)[number];
/** Alerts only some builds offer; the settings list them where they exist. `power`: an
 * earning Mac on battery for 2 minutes, its battery at 30% and 15%, a charger that can't
 * keep up. `offline`: offline notices (Guardian G7, turned on in their own card): the phone
 * switch lets the Mac prepare the "offline" notice, the Mac switch shows the "back" note on
 * the Mac too. Not urgent: they wait for quiet hours like ordinary alerts. */
export const OPTIONAL_KINDS = ['power', 'offline'] as const;
export type OptionalKind = (typeof OPTIONAL_KINDS)[number];
export type AnyKind = Kind | OptionalKind;
export const CHANNELS = ['mac', 'phone'] as const;
export type Channel = (typeof CHANNELS)[number];
export type Switches = Record<Channel, boolean>;

export type Settings = {
  kinds: Record<Kind, Switches> & Partial<Record<OptionalKind, Switches>>;
  earnings: { usdPerHour: number; minutes: number };
  quietHours: { enabled: boolean; start: string; end: string };
  phoneAmounts: boolean;
};
/** A save sends only the part that changed; the server merges it. */
export type SettingsChange = {
  kinds?: Partial<Record<AnyKind, Partial<Switches>>>;
  earnings?: Partial<Settings['earnings']>;
  quietHours?: Partial<Settings['quietHours']>;
  phoneAmounts?: boolean;
};
export type Limit = { min: number; max: number; step: number };
export type Limits = { usdPerHour: Limit; minutes: Limit };
export type MacStatus = {
  /** The Mac app's notification relay asked for alerts in the last 2 minutes. */
  available: boolean;
  permission: 'granted' | 'denied' | 'notDetermined' | 'unknown';
  lastPolledAt: number | null;
  lastDeliveredAt: number | null;
  pending: number;
};
export type RecentAlert = {
  kind: string;
  at: number;
  title: string;
  channels: Channel[];
};
export type EarningsNow = {
  usdPerHour: number | null;
  minutes: number;
  coverage: number;
};
/** This Mac's power now and setup hints, where the build has power alerts. */
export type PowerView = {
  /** 'draining': on power, but the charger can't keep up with the load. */
  source: 'ac' | 'battery' | 'draining' | 'ups' | null;
  percent: number | null;
  /** "about 1 h 40 min" until it sleeps, at the recent drain. */
  runway: string | null;
  hints: { id: string; text: string }[];
};
export type NotificationsView = {
  settings: Settings;
  limits: Limits;
  mac: MacStatus;
  earningsNow: EarningsNow | null;
  recent: RecentAlert[];
  /** Phones (and browsers) subscribed for this account; null when unknown. */
  phones: number | null;
  /** Viewed from the phone (the reply says so; older replies leave it out). */
  remote: boolean;
  power: PowerView | null;
};

/** The contract's limits, for a response that leaves them out. */
export const LIMITS: Limits = {
  usdPerHour: { min: 0.01, max: 10, step: 0.01 },
  minutes: { min: 10, max: 240, step: 5 },
};

export const KIND_LABELS: Record<AnyKind, string> = {
  earningsHigh: 'Earnings running high',
  switchConsidered: 'Manager considering a switch',
  modelSwitched: 'Model switched',
  problems: 'Problems',
  demandSpike: 'Demand spikes',
  networkNews: 'New models on the network',
  tinyRequests: 'Near-zero pay jobs',
  networkLow: 'Network demand low',
  power: 'Power and sleep',
  offline: 'Offline notices',
};

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const time = (v: unknown): number | null => (finite(v) ? v : null);
const clock = /^([01]\d|2[0-3]):([0-5]\d)$/;
const sources: readonly string[] = ['ac', 'battery', 'draining', 'ups'];
const permissions: readonly string[] = [
  'granted',
  'denied',
  'notDetermined',
  'unknown',
];

function readSettings(v: unknown): Settings | null {
  if (!record(v)) return null;
  const { kinds, earnings, quietHours, phoneAmounts } = v;
  if (!record(kinds) || !record(earnings) || !record(quietHours)) return null;
  const out = {} as Settings['kinds'];
  for (const kind of [...KINDS, ...OPTIONAL_KINDS]) {
    const channels = kinds[kind];
    if (channels === undefined && isOptional(kind)) continue;
    if (
      !record(channels) ||
      typeof channels.mac !== 'boolean' ||
      typeof channels.phone !== 'boolean'
    )
      return null;
    out[kind] = { mac: channels.mac, phone: channels.phone };
  }
  if (
    !finite(earnings.usdPerHour) ||
    !finite(earnings.minutes) ||
    typeof quietHours.enabled !== 'boolean' ||
    typeof quietHours.start !== 'string' ||
    typeof quietHours.end !== 'string' ||
    typeof phoneAmounts !== 'boolean'
  )
    return null;
  return {
    kinds: out,
    earnings: { usdPerHour: earnings.usdPerHour, minutes: earnings.minutes },
    quietHours: {
      enabled: quietHours.enabled,
      start: quietHours.start,
      end: quietHours.end,
    },
    phoneAmounts,
  };
}

const isOptional = (kind: AnyKind): kind is OptionalKind =>
  (OPTIONAL_KINDS as readonly string[]).includes(kind);

function readPower(v: unknown): PowerView | null {
  if (!record(v)) return null;
  return {
    source:
      typeof v.source === 'string' && sources.includes(v.source)
        ? (v.source as PowerView['source'])
        : null,
    percent: finite(v.percent) ? v.percent : null,
    runway: typeof v.runway === 'string' && v.runway ? v.runway : null,
    hints: (Array.isArray(v.hints) ? v.hints : [])
      .filter(
        (h): h is { id: string; text: string } =>
          record(h) &&
          typeof h.id === 'string' &&
          typeof h.text === 'string' &&
          !!h.text,
      )
      .slice(0, 4)
      .map((h) => ({ id: h.id, text: h.text })),
  };
}

function readLimit(v: unknown, fallback: Limit): Limit {
  return record(v) &&
    finite(v.min) &&
    finite(v.max) &&
    finite(v.step) &&
    v.min <= v.max &&
    v.step > 0
    ? { min: v.min, max: v.max, step: v.step }
    : fallback;
}

/** The GET/POST response, keeping only what the card uses; null when the
 * settings or the Mac status can't be read (the card shows an update hint). */
export function readNotifications(v: unknown): NotificationsView | null {
  if (!record(v)) return null;
  const settings = readSettings(v.settings);
  const { mac, earningsNow: now } = v;
  if (!settings || !record(mac) || typeof mac.available !== 'boolean')
    return null;
  const limits = record(v.limits) ? v.limits : {};
  const phone = record(v.phone) ? v.phone : {};
  return {
    settings,
    limits: {
      usdPerHour: readLimit(limits.usdPerHour, LIMITS.usdPerHour),
      minutes: readLimit(limits.minutes, LIMITS.minutes),
    },
    mac: {
      available: mac.available,
      permission:
        typeof mac.permission === 'string' &&
        permissions.includes(mac.permission)
          ? (mac.permission as MacStatus['permission'])
          : 'unknown',
      lastPolledAt: time(mac.lastPolledAt),
      lastDeliveredAt: time(mac.lastDeliveredAt),
      pending: finite(mac.pending) ? mac.pending : 0,
    },
    earningsNow:
      record(now) &&
      (now.usdPerHour === null || finite(now.usdPerHour)) &&
      finite(now.minutes) &&
      finite(now.coverage)
        ? {
            usdPerHour: now.usdPerHour as number | null,
            minutes: now.minutes,
            coverage: now.coverage,
          }
        : null,
    recent: (Array.isArray(v.recent) ? v.recent : [])
      .filter(
        (a): a is RecentAlert =>
          record(a) &&
          typeof a.kind === 'string' &&
          finite(a.at) &&
          typeof a.title === 'string' &&
          Array.isArray(a.channels),
      )
      .slice(0, 10)
      .map((a) => ({
        kind: a.kind,
        at: a.at,
        title: a.title,
        // A channel added later (email) is left out rather than dropping the alert.
        channels: CHANNELS.filter((c) => a.channels.includes(c)),
      })),
    phones: finite(phone.subscriptionCount) ? phone.subscriptionCount : null,
    remote: v.remote === true,
    power: readPower(v.power),
  };
}

/** The alerts to show: the six, then the optional ones this build has. */
export const shownKinds = (settings: Settings): AnyKind[] => [
  ...KINDS,
  ...OPTIONAL_KINDS.filter((kind) => settings.kinds[kind]),
];

/** One alert's switches (off for an optional one the build lacks). */
export const channelsOf = (settings: Settings, kind: AnyKind): Switches =>
  settings.kinds[kind] ?? { mac: false, phone: false };

const defined = <T extends object>(v: T | undefined) =>
  Object.fromEntries(
    Object.entries(v ?? {}).filter(([, value]) => value !== undefined),
  ) as Partial<T>;

/** `settings` with a partial save applied, as the server merges it. */
export function mergeSettings(
  settings: Settings,
  change: SettingsChange,
): Settings {
  const kinds: Partial<Record<AnyKind, Switches>> = { ...settings.kinds };
  for (const kind of [...KINDS, ...OPTIONAL_KINDS]) {
    const channels = change.kinds?.[kind];
    const current = kinds[kind];
    if (channels && current) kinds[kind] = { ...current, ...defined(channels) };
  }
  return {
    kinds: kinds as Settings['kinds'],
    earnings: { ...settings.earnings, ...defined(change.earnings) },
    quietHours: { ...settings.quietHours, ...defined(change.quietHours) },
    phoneAmounts: change.phoneAmounts ?? settings.phoneAmounts,
  };
}

/** Saved settings with the saves still on their way applied in order. */
export const applyChanges = (
  settings: Settings,
  changes: readonly SettingsChange[],
) => changes.reduce(mergeSettings, settings);

export type Checked<T> = { ok: true; value: T } | { ok: false; error: string };

const onStep = (value: number, step: number) =>
  Math.abs(value / step - Math.round(value / step)) < 1e-6;
const decimals = (step: number) =>
  Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));

/** An hourly amount typed as "0.30" (a number field's text). */
export function checkAmount(text: string, limit: Limit): Checked<number> {
  const places = decimals(limit.step);
  const error = `Choose an amount from $${limit.min.toFixed(places)} to $${limit.max.toFixed(places)} an hour.`;
  const value = text.trim() === '' ? NaN : Number(text);
  if (!Number.isFinite(value) || value < limit.min || value > limit.max)
    return { ok: false, error };
  if (!onStep(value, limit.step))
    return {
      ok: false,
      error: `Use at most ${places} decimals, like ${(0.3).toFixed(places)}.`,
    };
  return { ok: true, value: Number(value.toFixed(places)) };
}

/** The same hourly amount typed in cents ("30" for 30¢/h; pass 2: every rate is ¢/h). The
 * Mac still stores dollars, so the value is dollars, checked against the same limits. */
export function checkCents(text: string, limit: Limit): Checked<number> {
  const places = decimals(limit.step);
  const c = (usd: number) =>
    `${Number((usd * 100).toFixed(Math.max(0, places - 2)))}¢`;
  const error = `Choose ${c(limit.min)} to ${c(limit.max)} an hour.`;
  const value = text.trim() === '' ? NaN : Number(text) / 100;
  if (
    !Number.isFinite(value) ||
    value < limit.min - 1e-9 ||
    value > limit.max + 1e-9
  )
    return { ok: false, error };
  if (!onStep(value, limit.step))
    return {
      ok: false,
      error:
        places <= 2
          ? 'Use whole cents, like 30.'
          : `Use at most ${places - 2} decimals, like ${(30).toFixed(places - 2)}.`,
    };
  return { ok: true, value: Number(value.toFixed(places)) };
}

/** Whole minutes in the allowed range and steps. */
export function checkMinutes(text: string, limit: Limit): Checked<number> {
  const value = text.trim() === '' ? NaN : Number(text);
  if (
    !Number.isInteger(value) ||
    value < limit.min ||
    value > limit.max ||
    !onStep(value, limit.step)
  )
    return {
      ok: false,
      error: `Choose ${limit.min} to ${limit.max} minutes, in steps of ${limit.step}.`,
    };
  return { ok: true, value };
}

/** A time field's "HH:MM" (some browsers add ":00" seconds). */
export function checkClock(text: string): Checked<string> {
  const value =
    text.length === 8 && text.endsWith(':00') ? text.slice(0, 5) : text;
  return clock.test(value)
    ? { ok: true, value }
    : { ok: false, error: 'Use a time like 22:00.' };
}

/** "30 minutes", "1 hour", "90 minutes", "4 hours". */
export const minutesText = (minutes: number) =>
  minutes % 60 === 0
    ? `${minutes / 60} hour${minutes === 60 ? '' : 's'}`
    : `${minutes} minutes`;

/** Quiet hours are off unless the owner turns them on (Andrew, Sep 30). */
const quietOn = (settings: Settings) =>
  settings.quietHours.enabled &&
  settings.quietHours.start !== settings.quietHours.end;

/** The short line under each alert (Andrew, Oct 8: a few words; the Quiet hours line says
 * which alerts come through quiet hours). */
export function kindDetail(kind: AnyKind, settings: Settings): string {
  switch (kind) {
    case 'earningsHigh':
      return `${rate(settings.earnings.usdPerHour)} or more for ${minutesText(settings.earnings.minutes)}`;
    case 'switchConsidered':
      return 'Watching a better model, and switching';
    case 'modelSwitched':
      return 'The Mac changed models, and why';
    case 'problems':
      return 'No work, no model loaded, or a recovery';
    case 'demandSpike':
      return 'A model gets much busier';
    case 'networkNews':
      return 'Ones that pay as much as yours';
    case 'tinyRequests':
      return 'Most jobs start paying almost nothing';
    case 'networkLow':
      return 'Paid work unusually low for 6 hours';
    case 'power':
      return 'On battery: 2 min, 30%, 15%';
    case 'offline':
      return 'Offline (phone only) and back. Turn on below.';
  }
}

/** Behind the Power and sleep row's ⓘ: when it alerts, and whether quiet hours hold it. */
export function powerAbout(settings: Settings): string {
  return `Alerts when this Mac earns on battery for 2 minutes, then at 30% and 15%, so it doesn’t sleep unnoticed.${quietOn(settings) ? ' They come through quiet hours.' : ''}`;
}

/** The line under Quiet hours. Off (the default, Andrew Sep 30): alerts come right away and
 * the phone's own Focus or Sleep mode can silence nights. On: which of the alerts that are on
 * still come through. Offline notices aren't among them: while quiet hours are on they wait,
 * unless their own card's "Also during quiet hours" lets them through. */
export function quietHoursDetail(settings: Settings): string {
  if (!quietOn(settings))
    return 'Off · alerts come right away';
  const on = (kind: AnyKind) => {
    const s = settings.kinds[kind];
    return !!s && (s.mac || s.phone);
  };
  const through = [
    on('problems') ? 'problems' : '',
    on('power') ? 'battery warnings' : '',
  ].filter(Boolean);
  return through.length
    ? `Alerts wait, except ${through.join(' and ')}`
    : 'Alerts wait until they end';
}

/** Under the list when no phone is subscribed yet but a shown alert has Phone on (offline
 * notices included: they reach only a phone), else null. `phones`: null when unknown. */
export function noPhoneLine(
  settings: Settings,
  phones: number | null,
): string | null {
  return phones === 0 &&
    shownKinds(settings).some((kind) => channelsOf(settings, kind).phone)
    ? 'No phone set up yet · enable it below.'
    : null;
}

/** "Now: on battery · 85% · about 1 h 40 min until it sleeps", under the power alert. */
export function powerHint(power: PowerView | null): string | null {
  if (!power?.source) return null;
  const percent = power.percent == null ? '' : `${Math.round(power.percent)}%`;
  const parts =
    power.source === 'ac'
      ? [percent ? `on power, battery ${percent}` : 'on power']
      : power.source === 'ups'
        ? ['on UPS power']
        : [
            power.source === 'battery'
              ? 'on battery'
              : 'battery draining on power',
            percent,
            power.runway ? `${power.runway} until it sleeps` : '',
          ];
  return `Now: ${parts.filter(Boolean).join(' · ')}`;
}

/** "Last 30 min: 21¢/h", under the earnings threshold; null without a reading. */
export function earningsHint(now: EarningsNow | null): string | null {
  if (!now || now.usdPerHour == null) return null;
  const measured = Math.round(
    now.minutes * Math.min(1, Math.max(0, now.coverage)),
  );
  return `Last ${now.minutes} min: ${rate(now.usdPerHour)}${
    measured > 0 && now.coverage < 0.9 ? `, from ${measured} min of data` : ''
  }`;
}

/** The line next to the card's title. */
export function settingsSummary(settings: Settings): string {
  const kinds = shownKinds(settings);
  const switches = kinds.map((k) => channelsOf(settings, k));
  const on = switches.filter((s) => s.mac || s.phone).length;
  if (!on) return 'All off';
  const mac = switches.some((s) => s.mac);
  const phone = switches.some((s) => s.phone);
  const quiet = settings.quietHours;
  return [
    `${on} of ${kinds.length} on`,
    mac && phone ? 'Mac and phone' : mac ? 'Mac only' : 'Phone only',
    quietOn(settings) ? `quiet ${quiet.start}–${quiet.end}` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** Where a recent alert went: "Mac and phone", "Mac", "Phone" or "". */
export function channelsText(channels: readonly Channel[]): string {
  const mac = channels.includes('mac');
  const phone = channels.includes('phone');
  return mac && phone ? 'Mac and phone' : mac ? 'Mac' : phone ? 'Phone' : '';
}

/** The Mac's delivery state in plain words. `remote`: viewed from the phone. */
export function macStatus(
  mac: MacStatus,
  remote: boolean,
): { text: string; problem: boolean } {
  const where = remote ? 'your Mac' : 'this Mac';
  if (!mac.available)
    return {
      text: `Starts when BloomGauge is open on ${where}.`,
      problem: false,
    };
  if (mac.permission === 'denied')
    return {
      text: 'Mac notifications are off in System Settings → Notifications → BloomGauge.',
      problem: true,
    };
  if (mac.permission === 'notDetermined')
    return {
      text: 'The first alert asks you to allow them.',
      problem: false,
    };
  return {
    text: remote ? 'Alerts show on your Mac, with amounts.' : 'Alerts show here, with amounts.',
    problem: false,
  };
}
