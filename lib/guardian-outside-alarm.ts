/**
 * Offline notices (Guardian G7, native/guardian_heartbeat.py; GET/POST /api/guardian/alarm):
 * opt-in check-ins with bloomformac.com every 5 minutes, so the owner's phone gets an ordinary
 * notification when this Mac stops checking in. The code keeps its internal names (the route,
 * OutsideAlarm, the Alarm* types); no text a user sees says "alarm" or "alert" (Andrew, Sep 29).
 * Builds without Guardian answer 404 and the card hides. Pure shaping, checks and texts, with
 * the clocks passed in; the card is components/dashboard/guardian-outside-alarm.tsx.
 */

export type AlarmPhase = 'off' | 'starting' | 'on' | 'turning-off';
export type AlarmSettings = {
  graceSec: number;
  /** Notices may also arrive during quiet hours. Off (the default): they wait for their end. */
  duringQuiet: boolean;
  lidAlert: boolean;
  snoozeUntil: number | null;
};
export type AlarmProblem = {
  code: string;
  text: string;
  retryAt: number | null;
};
export type AlarmIncident = {
  id: string;
  state: string | null;
  silentSince: number | null;
  resolvedAt: number | null;
  alertedAt: number | null;
  note: string | null;
};
export type AlarmTest = {
  pending: boolean;
  requestedAt: number | null;
  at: number | null;
  phones: number;
  delivered: number;
  /** Phones whose push service refused the test, and its reason (e.g. BadJwtToken). */
  refused: number;
  reason: string | null;
  /** The website's limit: another test works after this (a minute, or the daily cap). */
  retryAt: number | null;
  error: string | null;
};
export type AlarmView = {
  enabled: boolean;
  phase: AlarmPhase;
  remote: boolean;
  /** At least one phone can receive BloomGauge notifications (v1 needs one). */
  phoneReady: boolean;
  phones: number;
  /** Phone is on for Offline notices under Notifications. Off: this Mac seals nothing, so the
   * website can't notify, a test is refused and Turn on is refused. */
  phoneSwitch: boolean;
  /** The last status word sent (STATE_WORDS). */
  state: string | null;
  expectWithinSec: number | null;
  /** The website expects a next check-in; false while this Mac is quiet on purpose. */
  armed: boolean | null;
  lastCheckInAt: number | null;
  /** When the website notifies the phone if nothing arrives (this Mac's clock). It doesn't
   * include a wait for quiet hours. */
  alertAt: number | null;
  nextCheckInAt: number | null;
  settings: AlarmSettings;
  graces: number[];
  /** This Mac's quiet hours under Notifications ("HH:MM", local). */
  quietHours: {
    enabled: boolean;
    start: string | null;
    end: string | null;
    /** On, and at most 12 hours: a notice can wait for their end. */
    usable: boolean;
  };
  sealed: { phones: number | null; expiresAt: number | null };
  problem: AlarmProblem | null;
  deletion: {
    pending: boolean;
    nextAttemptAt: number | null;
    paused: boolean;
    deletedAt: number | null;
  };
  test: AlarmTest | null;
  incidents: AlarmIncident[];
  /** After website maintenance the website may hold notices until then (65 min at most). */
  resumeBy: number | null;
  /** The first 8 characters of the check-ins' random ID, for deletion requests. */
  alarmId: string | null;
  privacyUrl: string;
  host: string;
  /** A development build talking to BK Release's staging website, not bloomformac.com. */
  development: boolean;
};

export type AlarmAction =
  | {
      action: 'enable';
      consent: true;
      settings?: Partial<Omit<AlarmSettings, 'snoozeUntil'>>;
    }
  | { action: 'disable' }
  | {
      action: 'settings';
      settings: Partial<Omit<AlarmSettings, 'snoozeUntil'>>;
    }
  | { action: 'snooze'; choice: SnoozeChoice }
  | { action: 'test' }
  | { action: 'retry-delete' };

/** The route's word is "snooze"; the card says Pause. */
export type SnoozeChoice = '1h' | '4h' | '8am' | 'off';
export const SNOOZE_CHOICES: readonly (readonly [SnoozeChoice, string])[] = [
  ['1h', 'For 1 hour'],
  ['4h', 'For 4 hours'],
  ['8am', 'Until 8 AM'],
];

/** The status words a check-in sends, as the card says them. */
export const STATE_WORDS: Record<string, string> = {
  earning: 'earning',
  ready: 'ready',
  stopped: 'stopped',
  paused: 'paused',
  updating: 'updating',
  'sleeping-soon': 'going to sleep',
  'shutting-down': 'shutting down',
};

/** The card's fixed texts (Offline notice spec, Sep 29). */
export const TEXT = {
  title: 'Tell me if this Mac goes offline',
  details: 'What is sent, and what is never sent',
  sent: 'Each check-in sends: a random ID made just for these notices, the BloomGauge version, one status word like “earning” or “going to sleep”, when to expect the next check-in, and your notice settings (how long to wait; your quiet hours and time zone only if notices wait for them). BloomGauge also checks in when this Mac sleeps, wakes, restarts or quits.',
  sealed:
    'A few times a day it also sends the notification your phone will show, locked on this Mac so only your phone can open it, your phone’s push address from Apple, Google or Mozilla, and this Mac’s public push key with a signed pass for that address (valid up to 22 hours). The website can deliver the notification but can’t read or change it.',
  never:
    'Never sent where the website can read it: earnings or balances, Darkbloom account or device IDs, model names, hardware details or logs. (The locked notification names your Mac and may give its battery level.)',
  kept: 'The website keeps only the latest check-in. It deletes it 30 days after the last one, or right away when you turn offline notices off.',
  privacy: 'Privacy details ↗',
  consentTitle: 'Offline notice check-ins',
  consent:
    'Check in with bloomformac.com every 5 minutes so it can notify my phone if this Mac goes offline.',
  consentNeeded: 'Tick the box to agree to the check-ins.',
  needsPhone: 'Turn on phone notifications first (above).',
  phoneOff: 'Turn on Phone for Offline notices above.',
  closed: 'Quitting BloomGauge turns offline notices off.',
  macOnly: 'Turn on from BloomGauge on the Mac.',
  waitBefore: 'Notify after',
  waitAfter: 'offline',
  waitLabel: 'Notify after this long offline',
  lid: 'Also notify me when the lid closes',
  lidDetail: 'A closed lid puts this Mac to sleep unless a display is connected.',
  quiet: 'Also during quiet hours',
  quietOff: 'Quiet hours are off.',
  quietTooLong: 'Quiet hours over 12 hours can’t hold a notice.',
  history: 'Times offline',
  notLive: 'Not live right now.',
  unreadable: 'Offline notices couldn’t be read. Update BloomGauge.',
  connecting: 'Not connected yet.',
  saveFailed: 'Could not save this. Try again.',
  interrupted: 'Interrupted · checking…',
  turnOn: 'Turn on offline notices',
  turningOn: 'Turning on…',
  test: 'Send a test notification',
  testPending: 'Test on its way.',
  testsPaused: 'Tests paused · website maintenance.',
  testLimit: 'Test limit reached · try later.',
  pauseLabel: 'Pause offline notices',
  pause: 'Pause…',
  paused: 'Paused',
  resume: 'Resume now',
  turnOff: 'Turn off…',
  confirmOff: 'Turn off and delete check-ins',
  keepOn: 'Keep them on',
  retry: 'Retry now',
} as const;

export function graceLabel(seconds: number) {
  return `${Math.round(seconds / 60)} minutes`;
}

/** 58 copy cut: the card's one line; explainText and the details are behind its ⓘ. */
export const shortExplain = (graceSec = 900) =>
  `Notifies your phone if check-ins stop for ${graceLabel(graceSec)}.`;

/** What happens, with the chosen wait (15 minutes unless changed). */
export const explainText = (graceSec = 900) =>
  `A Mac that’s asleep, crashed, unplugged or offline can’t send a notification itself. With offline notices on, BloomGauge checks in with bloomformac.com every 5 minutes. If the check-ins stop for ${graceLabel(graceSec)} while this Mac should be running, you get a notification on your phone. Shut Down, Log Out, quitting BloomGauge and a pause or stop you made don’t count. When the Mac is back, BloomGauge tells you what happened (after your quiet hours, if you turned them on).`;

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const time = (v: unknown): v is number | null => v === null || finite(v);
const text = (v: unknown, limit = 600): v is string =>
  typeof v === 'string' && v.length <= limit;
const maybeText = (v: unknown, limit = 600): v is string | null =>
  v === null || text(v, limit);
const PHASES: readonly string[] = ['off', 'starting', 'on', 'turning-off'];

function readIncident(v: unknown): AlarmIncident | null {
  if (
    !record(v) ||
    !text(v.id, 16) ||
    !maybeText(v.state ?? null, 16) ||
    !time(v.silentSince ?? null) ||
    !time(v.resolvedAt ?? null) ||
    !time(v.alertedAt ?? null) ||
    !maybeText(v.note ?? null, 300)
  )
    return null;
  return {
    id: v.id,
    state: (v.state ?? null) as string | null,
    silentSince: (v.silentSince ?? null) as number | null,
    resolvedAt: (v.resolvedAt ?? null) as number | null,
    alertedAt: (v.alertedAt ?? null) as number | null,
    note: (v.note ?? null) as string | null,
  };
}

function readTest(v: unknown): AlarmTest | null | undefined {
  if (v === null || v === undefined) return null;
  if (
    !record(v) ||
    typeof v.pending !== 'boolean' ||
    !time(v.requestedAt ?? null) ||
    !time(v.at ?? null) ||
    !finite(v.phones) ||
    !finite(v.delivered) ||
    !(v.refused === undefined || finite(v.refused)) ||
    !maybeText(v.reason ?? null, 40) ||
    !time(v.retryAt ?? null) ||
    !maybeText(v.error ?? null, 300)
  )
    return undefined;
  return {
    pending: v.pending,
    requestedAt: (v.requestedAt ?? null) as number | null,
    at: (v.at ?? null) as number | null,
    phones: v.phones,
    delivered: v.delivered,
    refused: (v.refused ?? 0) as number,
    reason: (v.reason ?? null) as string | null,
    retryAt: (v.retryAt ?? null) as number | null,
    error: (v.error ?? null) as string | null,
  };
}

/** The view from a GET or POST reply, or null when it doesn't fit (an older or newer Mac). */
export function readAlarm(value: unknown): AlarmView | null {
  const v = value;
  if (!record(v) || v.available !== true || typeof v.enabled !== 'boolean')
    return null;
  const { settings, quietHours, sealed, deletion } = v;
  if (
    !text(v.phase, 16) ||
    !PHASES.includes(v.phase) ||
    typeof v.phoneReady !== 'boolean' ||
    !finite(v.phones) ||
    typeof v.phoneSwitch !== 'boolean' ||
    !maybeText(v.state ?? null, 20) ||
    !time(v.expectWithinSec ?? null) ||
    !(
      v.armed === null ||
      v.armed === undefined ||
      typeof v.armed === 'boolean'
    ) ||
    !time(v.lastCheckInAt ?? null) ||
    !time(v.alertAt ?? null) ||
    !time(v.nextCheckInAt ?? null) ||
    !record(settings) ||
    !finite(settings.graceSec) ||
    typeof settings.duringQuiet !== 'boolean' ||
    typeof settings.lidAlert !== 'boolean' ||
    !time(settings.snoozeUntil ?? null) ||
    !Array.isArray(v.graces) ||
    !v.graces.every(finite) ||
    !record(quietHours) ||
    typeof quietHours.enabled !== 'boolean' ||
    !maybeText(quietHours.start ?? null, 5) ||
    !maybeText(quietHours.end ?? null, 5) ||
    typeof quietHours.usable !== 'boolean' ||
    !record(sealed) ||
    !time(sealed.phones ?? null) ||
    !time(sealed.expiresAt ?? null) ||
    !record(deletion) ||
    typeof deletion.pending !== 'boolean' ||
    !time(deletion.nextAttemptAt ?? null) ||
    typeof deletion.paused !== 'boolean' ||
    !time(deletion.deletedAt ?? null) ||
    !Array.isArray(v.incidents) ||
    !time(v.resumeBy ?? null) ||
    !maybeText(v.alarmId ?? null, 8) ||
    !text(v.privacyUrl, 200) ||
    !v.privacyUrl.startsWith('https://') ||
    !text(v.host, 100) ||
    !(v.development === undefined || typeof v.development === 'boolean')
  )
    return null;
  let problem: AlarmProblem | null = null;
  if (v.problem !== null && v.problem !== undefined) {
    const p = v.problem;
    if (
      !record(p) ||
      !text(p.code, 20) ||
      !text(p.text, 300) ||
      !time(p.retryAt ?? null)
    )
      return null;
    problem = {
      code: p.code,
      text: p.text,
      retryAt: (p.retryAt ?? null) as number | null,
    };
  }
  const test = readTest(v.test);
  if (test === undefined) return null;
  const incidents = v.incidents.slice(0, 10).map(readIncident);
  if (incidents.some((i) => i === null)) return null;
  return {
    enabled: v.enabled,
    phase: v.phase as AlarmPhase,
    remote: v.remote === true,
    phoneReady: v.phoneReady,
    phones: v.phones,
    phoneSwitch: v.phoneSwitch,
    state: (v.state ?? null) as string | null,
    expectWithinSec: (v.expectWithinSec ?? null) as number | null,
    armed: (v.armed ?? null) as boolean | null,
    lastCheckInAt: (v.lastCheckInAt ?? null) as number | null,
    alertAt: (v.alertAt ?? null) as number | null,
    nextCheckInAt: (v.nextCheckInAt ?? null) as number | null,
    settings: {
      graceSec: settings.graceSec,
      duringQuiet: settings.duringQuiet,
      lidAlert: settings.lidAlert,
      snoozeUntil: (settings.snoozeUntil ?? null) as number | null,
    },
    graces: v.graces as number[],
    quietHours: {
      enabled: quietHours.enabled,
      start: (quietHours.start ?? null) as string | null,
      end: (quietHours.end ?? null) as string | null,
      usable: quietHours.usable,
    },
    sealed: {
      phones: (sealed.phones ?? null) as number | null,
      expiresAt: (sealed.expiresAt ?? null) as number | null,
    },
    problem,
    deletion: {
      pending: deletion.pending,
      nextAttemptAt: (deletion.nextAttemptAt ?? null) as number | null,
      paused: deletion.paused,
      deletedAt: (deletion.deletedAt ?? null) as number | null,
    },
    test,
    incidents: incidents as AlarmIncident[],
    resumeBy: (v.resumeBy ?? null) as number | null,
    alarmId: (v.alarmId ?? null) as string | null,
    privacyUrl: v.privacyUrl,
    host: v.host,
    development: v.development === true,
  };
}

/** What a reply from the route means for the card. `write`: a POST, whose refusals carry the
 * Mac's own words. A read's 404 is a build without offline notices (see nextMisses). */
export type Reply = { view: AlarmView } | { missing: true } | { error: string };

export function readReply(status: number, body: unknown, write = false): Reply {
  if (!write && status === 404) return { missing: true };
  if (status < 200 || status > 299) {
    if (!write) return { error: TEXT.connecting };
    return {
      error:
        record(body) && text(body.error, 300) && body.error
          ? body.error
          : TEXT.saveFailed,
    };
  }
  const view = readAlarm(body);
  return view ? { view } : { error: TEXT.unreadable };
}

/** Reads without offline notices (404s) since the last good read. One can be a passing hiccup
 * (a restart during an update), so the card hides only after two. */
export function nextMisses(
  misses: number,
  reply: Reply,
): { misses: number; hide: boolean } {
  const next = 'view' in reply ? 0 : 'missing' in reply ? misses + 1 : misses;
  return { misses: next, hide: next >= 2 };
}

/** How often the card reads: every 3 s while something is on its way (turning on or off, a
 * test), else every 30 s. */
export const pollMs = (view: AlarmView | null): number =>
  view &&
  (view.phase === 'starting' ||
    view.phase === 'turning-off' ||
    view.test?.pending)
    ? 3000
    : 30000;

/** The card shows wherever this build has offline notices (the route answers), so the
 * Notifications list's "Turn on under … below" always has it to point at. Without a phone it
 * says to turn phone notifications on first (enableBlocker). */
export const cardShown = (view: AlarmView | null): boolean => !!view;

const phonesText = (n: number) => (n === 1 ? '1 phone' : `${n} phones`);

/** A moment in the card's clock format ("7:12 AM"). */
export type Clock = (at: number) => string;

/** Quiet hours in the card's clock format. `label`: a time of day from minutes after midnight
 * ("10 PM"); `minutes`: a moment's minutes after local midnight (the quiet hours are this
 * Mac's; the card assumes the viewer shares its time zone, as its other times do). */
export type DayClock = {
  label: (minutes: number) => string;
  minutes: (at: number) => number;
};

/** "22:00" → minutes after midnight, or null. */
function dayMinutes(value: string | null): number | null {
  const match = value ? /^([01]\d|2[0-3]):([0-5]\d)$/.exec(value) : null;
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

/** This Mac's quiet hours as "10 PM–7 AM", or null when they have no valid window. */
export function quietRange(view: AlarmView, day: DayClock): string | null {
  const start = dayMinutes(view.quietHours.start);
  const end = dayMinutes(view.quietHours.end);
  return start != null && end != null && start !== end
    ? `${day.label(start)}–${day.label(end)}`
    : null;
}

/** The small text under "Also during quiet hours". */
export function quietText(view: AlarmView, day: DayClock): string {
  const range = quietRange(view, day);
  if (view.quietHours.usable)
    return `Off: waits until quiet hours end${range ? ` (${range})` : ''}.`;
  // On, with a valid window that isn't usable: longer than 12 hours.
  return view.quietHours.enabled && range ? TEXT.quietTooLong : TEXT.quietOff;
}

/** The quiet switch changes something only with quiet hours on and at most 12 hours. */
export const quietSwitchUsable = (view: AlarmView): boolean =>
  view.quietHours.usable;

/** When the website holds a notice due at `at` until quiet hours end: the end ("7 AM"), else
 * null (notices may come during quiet hours, or `at` isn't in them). */
function heldUntil(view: AlarmView, at: number, day: DayClock): string | null {
  const start = dayMinutes(view.quietHours.start);
  const end = dayMinutes(view.quietHours.end);
  if (
    view.settings.duringQuiet ||
    !view.quietHours.usable ||
    start == null ||
    end == null
  )
    return null;
  const minute = day.minutes(at);
  const inside =
    start < end
      ? start <= minute && minute < end
      : minute >= start || minute < end;
  return inside ? day.label(end) : null;
}

/** The one-line status under the title. `day`: when given, a notice that would come during
 * quiet hours says it waits for their end. */
export function statusLine(
  view: AlarmView,
  clock: Clock,
  day?: DayClock,
): string {
  if (view.phase === 'turning-off') {
    if (view.deletion.paused)
      return 'Deletion not confirmed · use Retry now.';
    return view.deletion.nextAttemptAt != null
      ? `Deletion not confirmed · retrying at ${clock(view.deletion.nextAttemptAt)}.`
      : 'Turning off…';
  }
  if (view.phase === 'off')
    return view.deletion.deletedAt != null
      ? `Off · check-ins deleted at ${clock(view.deletion.deletedAt)}.`
      : '';
  if (view.phase === 'starting')
    return 'Turning on…';
  const parts = ['Offline notices are on'];
  if (view.lastCheckInAt != null)
    parts.push(`Last check-in ${clock(view.lastCheckInAt)}`);
  // Nothing sealed (Phone off for Offline notices, or no phone): no promise and no count; the
  // phone-off line or the problem line says why.
  const reaches = view.phoneSwitch && view.sealed.phones !== 0;
  if (view.armed && view.alertAt != null) {
    const held = day ? heldUntil(view, view.alertAt, day) : null;
    if (reaches)
      parts.push(
        held
          ? `If silent, phone notified at ~${held} (quiet hours end)`
          : `If silent, phone notified at ~${clock(view.alertAt)}`,
      );
  } else if (view.armed === false)
    parts.push(
      view.state === 'updating'
        ? 'Paused while updating'
        : `Paused · Mac ${STATE_WORDS[view.state ?? ''] ?? 'quiet'} on purpose`,
    );
  return parts.join(' · ');
}

/** While on with Phone off for Offline notices: the card's own line, pointing at the switch.
 * It stands in for the website problem "switch" (problemLine), so it isn't said twice. */
export function phoneOffLine(view: AlarmView): string | null {
  return view.enabled && !view.phoneSwitch ? TEXT.phoneOff : null;
}

const pausedNow = (view: AlarmView, now: number) =>
  view.settings.snoozeUntil != null && view.settings.snoozeUntil > now;

export function pauseLine(
  view: AlarmView,
  now: number,
  clock: Clock,
): string | null {
  return pausedNow(view, now)
    ? `Paused until ${clock(view.settings.snoozeUntil as number)}.`
    : null;
}

/** The Pause menu: the text it shows, and its choices (Resume now while paused). */
export function pauseMenu(
  view: AlarmView,
  now: number,
): { text: string; choices: (readonly [SnoozeChoice, string])[] } {
  return pausedNow(view, now)
    ? { text: TEXT.paused, choices: [...SNOOZE_CHOICES, ['off', TEXT.resume]] }
    : { text: TEXT.pause, choices: [...SNOOZE_CHOICES] };
}

export function problemLine(view: AlarmView, clock: Clock): string | null {
  const problem = view.problem;
  if (!problem) return null;
  if (problem.code === 'switch' && phoneOffLine(view)) return null;
  return problem.retryAt != null &&
    ['unreachable', 'server', 'paused'].includes(problem.code)
    ? `${problem.text} Retrying at ${clock(problem.retryAt)}.`
    : problem.text;
}

export function testLine(view: AlarmView, clock: Clock): string | null {
  const test = view.test;
  if (!test) return null;
  if (test.pending) return 'Sending test…';
  const why = test.reason ? ` (${test.reason})` : '';
  if (test.at == null)
    return test.error
      ? `Test not sent: ${test.error}${
          test.retryAt != null
            ? ` Tests work again after ${clock(test.retryAt)}.`
            : ''
        }`
      : null;
  if (!test.delivered)
    return `Test sent · no phone accepted it${why}.`;
  const refused = test.refused
    ? `; ${test.refused === 1 ? '1 phone’s push service' : `${test.refused} phones’ push services`} refused it${why}`
    : '';
  return `Test sent to ${phonesText(test.phones)}${refused} · check your phone.`;
}

/** Once the website is back from maintenance, it may hold notices for up to 65 minutes. */
export function resumeLine(view: AlarmView, clock: Clock): string | null {
  return view.resumeBy != null
    ? `Maintenance over · notices may lag until ~${clock(view.resumeBy)}.`
    : null;
}

/** Why "Send a test notification" can't be pressed now, or null. */
export function testBlocked(view: AlarmView, now: number): string | null {
  if (view.test?.pending) return TEXT.testPending;
  if (!view.phoneSwitch) return TEXT.phoneOff;
  if (view.problem?.code === 'paused') return TEXT.testsPaused;
  const retry = view.test?.retryAt;
  return retry != null && retry > now ? TEXT.testLimit : null;
}

/** What happened in one time offline, for the list under the card. */
export function incidentLine(incident: AlarmIncident, clock: Clock): string {
  if (incident.note) return incident.note;
  const from =
    incident.silentSince != null ? clock(incident.silentSince) : null;
  const to = incident.resolvedAt != null ? clock(incident.resolvedAt) : null;
  const offline =
    from && to
      ? `Offline ${from}–${to}`
      : from
        ? `Offline since ${from}`
        : to
          ? `Offline until ${to}`
          : 'Offline';
  return incident.alertedAt != null
    ? `${offline}; your phone was notified at ${clock(incident.alertedAt)}.`
    : `${offline}.`;
}

/** The history disclosure's title: "Times offline · 2". */
export const historyTitle = (view: AlarmView): string =>
  `${TEXT.history} · ${view.incidents.length}`;

/** The check-ins' short ID, for asking to have the website's copy deleted. */
export function idLine(view: AlarmView): string | null {
  return view.alarmId
    ? `Check-in ID ${view.alarmId} (give it to support to have the website’s copy deleted).`
    : null;
}

/** A read failed: the card keeps the last state it had and says why. */
export const notLiveLine = (reason: string): string =>
  reason ? `${TEXT.notLive} ${reason}` : TEXT.notLive;

/** Development builds only: which website this Mac checks in with instead. */
export function developmentLine(view: AlarmView): string | null {
  return view.development
    ? `Development build: this Mac checks in with ${view.host} (a test website), not bloomformac.com.`
    : null;
}

/** Why the Turn on button is off, or null when it can be pressed. `remote`: viewed from the
 * phone (the card's own flag; the reply says so too). */
export function enableBlocker(
  view: AlarmView,
  consent: boolean,
  remote = false,
): string | null {
  if (remote || view.remote) return TEXT.macOnly;
  if (!view.phoneReady) return TEXT.needsPhone;
  if (!view.phoneSwitch) return TEXT.phoneOff;
  if (!consent) return TEXT.consentNeeded;
  return null;
}
