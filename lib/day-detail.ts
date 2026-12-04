// One calendar day explained (the day detail behind a cell of "Your earning days"):
// the /api/earnings/day payload, its check, and the plain words the detail shows.
// Wording lives here so it can be tested without React; money and model names are
// passed in (the dashboard's money() and shortModel()).
import { durationText } from './duration-text';
import type { EarningsTiers } from './daily-earnings';

export const DAY_DETAIL_DAYS = 30;

export type DayCause =
  | 'asleep'
  | 'mac-restart'
  | 'not-recorded'
  | 'stopped'
  | 'your-pick'
  | 'switch'
  | 'spike'
  | 'restore'
  | 'restart'
  | 'switch-failed'
  | 'load-failed'
  | 'pair-test'
  | 'network'
  | 'woke'
  | 'idle-unload'
  | 'unknown';
export type DaySegment = {
  start: number;
  end: number;
  state: 'ready' | 'dark' | 'asleep';
  jobs: number;
  usd: number;
  /** The selection that was ready (a pair is an @combo: id). */
  model?: string | null;
  cause?: DayCause;
  /** When the cause happened (a switch command, a stop, a network problem's start). */
  at?: number;
  /** The model a switch, restore or pick was moving to. */
  target?: string | null;
  sleep?: 'battery' | 'lid' | 'idle' | 'requested' | 'heat' | null;
  battery?: boolean;
  /** Brief maintenance wakes folded into this sleep. */
  wakes?: number;
  /** A restart BloomGauge held back meanwhile, in its own words. */
  held?: string;
  endedBy?: { kind: string; at: number; model: string | null };
};
export type DayModel = {
  model: string;
  usd: number;
  jobs: number;
  tokens: number | null;
  readyHours: number;
  usdPerReadyHour: number | null;
  typicalReadyHours: number;
  typicalUsdPerReadyHour: number | null;
};
export type DayExcursion = {
  model: string;
  from: string | null;
  start: number;
  end: number;
  usd: number;
  jobs: number;
  gainUsd: number | null;
  trial: boolean;
  endReason: string | null;
};
export type DayEvent = {
  at: number;
  kind: string;
  model: string | null;
  detail: string;
};
export type DayDetail = {
  at: number;
  identified: boolean;
  date: string;
  timezone: string;
  start: number;
  end: number;
  to: number;
  through: number;
  today: boolean;
  status: 'complete' | 'today' | 'settling' | 'unknown';
  covered: boolean;
  uncoveredHours: number;
  usd: number;
  inferenceUsd: number;
  baseUsd: number;
  /** Sandbox jobs and other pay no model earned (absent from older Macs). */
  otherUsd?: number;
  basePeriods: number;
  otherMacs: boolean;
  jobs: number;
  models: DayModel[];
  hours: { ready: number; dark: number; asleep: number };
  segments: DaySegment[];
  quiet: { start: number; end: number; model: string | null }[];
  excursions: DayExcursion[];
  events: DayEvent[];
  eventsTruncated: boolean;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const text = (v: unknown) => typeof v === 'string';
const optionalText = (v: unknown) => v == null || typeof v === 'string';

export function validDayDetail(v: unknown): v is DayDetail {
  if (!v || typeof v !== 'object') return false;
  const d = v as DayDetail;
  const inDay = (a: unknown, b: unknown) =>
    finite(a) && finite(b) && b >= a && a >= d.start - 1 && b <= d.end + 1;
  return (
    [
      'at',
      'start',
      'end',
      'to',
      'through',
      'uncoveredHours',
      'usd',
      'inferenceUsd',
      'baseUsd',
      'basePeriods',
      'jobs',
    ].every((k) => finite(d[k as keyof DayDetail])) &&
    d.end > d.start &&
    d.to > d.start &&
    d.through >= d.start &&
    /^\d{4}-\d{2}-\d{2}$/.test(d.date) &&
    text(d.timezone) &&
    ['complete', 'today', 'settling', 'unknown'].includes(d.status) &&
    [d.identified, d.today, d.covered, d.otherMacs, d.eventsTruncated].every(
      (b) => typeof b === 'boolean',
    ) &&
    !!d.hours &&
    ['ready', 'dark', 'asleep'].every((k) =>
      finite(d.hours[k as keyof DayDetail['hours']]),
    ) &&
    Array.isArray(d.models) &&
    d.models.length <= 100 &&
    d.models.every(
      (m) =>
        m &&
        text(m.model) &&
        [m.usd, m.jobs, m.readyHours, m.typicalReadyHours].every(finite) &&
        [m.tokens, m.usdPerReadyHour, m.typicalUsdPerReadyHour].every(
          (x) => x === null || finite(x),
        ),
    ) &&
    Array.isArray(d.segments) &&
    d.segments.length <= 1000 &&
    d.segments.every(
      (s) =>
        s &&
        inDay(s.start, s.end) &&
        ['ready', 'dark', 'asleep'].includes(s.state) &&
        finite(s.jobs) &&
        finite(s.usd) &&
        optionalText(s.model) &&
        optionalText(s.target) &&
        (s.at === undefined || finite(s.at)) &&
        (s.held === undefined || text(s.held)) &&
        (s.endedBy === undefined ||
          (!!s.endedBy && text(s.endedBy.kind) && finite(s.endedBy.at))),
    ) &&
    Array.isArray(d.quiet) &&
    d.quiet.every((q) => q && inDay(q.start, q.end)) &&
    Array.isArray(d.excursions) &&
    d.excursions.length <= 50 &&
    d.excursions.every(
      (x) =>
        x &&
        text(x.model) &&
        optionalText(x.from) &&
        [x.start, x.end, x.usd, x.jobs].every(finite) &&
        x.end > x.start &&
        (x.gainUsd === null || finite(x.gainUsd)),
    ) &&
    Array.isArray(d.events) &&
    d.events.length <= 200 &&
    d.events.every(
      (e) =>
        e &&
        finite(e.at) &&
        text(e.kind) &&
        optionalText(e.model) &&
        text(e.detail),
    )
  );
}

/** Whether a calendar date (YYYY-MM-DD, local) is within the detail's 30 days. */
export function dayDetailAvailable(date: string, now = new Date()) {
  const day = new Date(date + 'T12:00:00');
  const today = new Date(now);
  today.setHours(12, 0, 0, 0);
  const back = Math.round((today.getTime() - day.getTime()) / 86400000);
  return Number.isFinite(back) && back >= 0 && back <= DAY_DETAIL_DAYS;
}

export type Words = {
  money: (usd: number | null | undefined) => string;
  name: (model: string) => string;
  /** Locale for clock times; the viewer's by default. */
  locale?: string | string[];
};

function clockFormat(timezone: string, locale?: string | string[]) {
  try {
    return new Intl.DateTimeFormat(locale ?? [], {
      hour: 'numeric',
      minute: '2-digit',
      timeZone: timezone,
    });
  } catch {
    return new Intl.DateTimeFormat(locale ?? [], {
      hour: 'numeric',
      minute: '2-digit',
    });
  }
}
/** "7:45 PM" in the day's time zone. */
export function clockAt(
  at: number,
  timezone: string,
  locale?: string | string[],
) {
  return clockFormat(timezone, locale).format(new Date(at * 1000));
}
/** "7:45 – 8:50 PM". */
export function clockRange(
  a: number,
  b: number,
  timezone: string,
  locale?: string | string[],
) {
  const format = clockFormat(timezone, locale);
  const joined = () =>
    `${format.format(new Date(a * 1000))} – ${format.format(new Date(b * 1000))}`;
  // Across midnight formatRange adds both dates; the times alone read better.
  if (localDate(a, timezone) !== localDate(b, timezone)) return joined();
  try {
    return format.formatRange(new Date(a * 1000), new Date(b * 1000));
  } catch {
    return joined();
  }
}
function localDate(at: number, timezone: string) {
  try {
    return new Intl.DateTimeFormat('en-CA', { timeZone: timezone }).format(
      new Date(at * 1000),
    );
  } catch {
    return new Date(at * 1000).toDateString();
  }
}
/** Local [hour 0–23, minute] of a time in the day's zone. */
function localTime(at: number, timezone: string): [number, number] {
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      hour: 'numeric',
      minute: 'numeric',
      hourCycle: 'h23',
      timeZone: timezone,
    }).formatToParts(new Date(at * 1000));
    const part = (type: string) =>
      Number.parseInt(parts.find((p) => p.type === type)?.value ?? '', 10);
    return [part('hour') % 24, part('minute')];
  } catch {
    const d = new Date(at * 1000);
    return [d.getHours(), d.getMinutes()];
  }
}
const hourAt = (at: number, timezone: string) => localTime(at, timezone)[0];
/** "45 min", "2 h 5 min" (lib/duration-text.ts). */
export function duration(hours: number) {
  if (!Number.isFinite(hours) || hours <= 0) return '0 min';
  return durationText(Math.max(1, hours * 60));
}
/** Overnight, in the morning, in the afternoon, in the evening. */
export function partOfDay(start: number, end: number, timezone: string) {
  const hour = hourAt((start + end) / 2, timezone);
  return hour < 6
    ? 'overnight'
    : hour < 12
      ? 'in the morning'
      : hour < 18
        ? 'in the afternoon'
        : 'in the evening';
}

const hoursOf = (s: { start: number; end: number }) => (s.end - s.start) / 3600;

/** A dark or asleep stretch's cause in a few words. */
export function causeLabel(seg: DaySegment, name: (m: string) => string) {
  const target = seg.target ? name(seg.target) : 'another model';
  switch (seg.cause) {
    case 'asleep':
      return seg.sleep === 'battery'
        ? 'Mac asleep: battery ran out'
        : seg.sleep === 'lid'
          ? 'Mac asleep: lid closed'
          : seg.sleep === 'heat'
            ? 'Mac asleep: it overheated'
            : seg.battery
              ? 'Mac asleep on battery'
              : seg.sleep
                ? 'Mac asleep'
                : 'Mac asleep or off';
    case 'mac-restart':
      return 'Mac restarted';
    case 'not-recorded':
      return 'BloomGauge wasn’t running';
    case 'stopped':
      return 'you stopped Darkbloom';
    case 'your-pick':
      return `your pick of ${target}`;
    case 'switch':
      return `switching to ${target}`;
    case 'spike':
      return `spike move to ${target}`;
    case 'restore':
      return seg.target ? `restoring ${target}` : 'restoring the model';
    case 'restart':
      return seg.target ? `restarting ${target}` : 'restarting Darkbloom';
    case 'switch-failed':
      return seg.target ? `switch to ${target} failed` : 'a switch failed';
    case 'load-failed':
      return 'the model failed to load';
    case 'pair-test':
      return 'a pair test';
    case 'network':
      return 'Darkbloom network problem';
    case 'woke':
      return 'reconnecting after the Mac woke';
    case 'idle-unload':
      return 'no work for an hour, model unloaded';
    default:
      return 'no recorded cause';
  }
}

/** One sentence for a timeline row, with times. */
export function causeSentence(
  seg: DaySegment,
  timezone: string,
  words: Pick<Words, 'name' | 'locale'>,
) {
  const clock = (at: number) => clockAt(at, timezone, words.locale);
  const target = seg.target ? words.name(seg.target) : 'another model';
  const at = seg.at != null ? ` at ${clock(seg.at)}` : '';
  let out: string;
  switch (seg.cause) {
    case 'asleep':
      out =
        seg.sleep === 'battery'
          ? 'The battery ran out and the Mac went to sleep.'
          : seg.sleep === 'lid'
            ? 'The lid was closed, so the Mac slept.'
            : seg.sleep === 'heat'
              ? 'The Mac overheated and went to sleep.'
              : seg.sleep
                ? 'The Mac was asleep.'
                : seg.battery
                  ? 'The Mac was asleep or off after running on battery.'
                  : 'No readings: the Mac was asleep or off, or BloomGauge was closed.';
      if (seg.wakes)
        out += ` It woke briefly ${seg.wakes === 1 ? 'once' : `${seg.wakes} times`} without loading a model.`;
      break;
    case 'mac-restart':
      out = `The Mac restarted${at}.`;
      break;
    case 'not-recorded':
      out =
        'BloomGauge wasn’t recording, but Darkbloom still got paid jobs, so the Mac was on.';
      break;
    case 'stopped':
      out = `You stopped Darkbloom${at}.`;
      break;
    case 'your-pick':
      out = `You picked ${target}${at}; loading a model takes a few minutes.`;
      break;
    case 'switch':
      out = `BloomGauge switched to ${target}${at}; loading a model takes a few minutes.`;
      break;
    case 'spike':
      out = `BloomGauge moved to ${target}${at} for a demand spike; loading takes a few minutes.`;
      break;
    case 'restore':
      out = `BloomGauge was bringing ${seg.target ? target : 'the model'} back${at}.`;
      break;
    case 'restart':
      out = `BloomGauge restarted ${seg.target ? target : 'Darkbloom'}${at}.`;
      break;
    case 'switch-failed':
      out = `A switch to ${target} failed${at}.`;
      break;
    case 'load-failed':
      out = `The model failed to load${at}.`;
      break;
    case 'pair-test':
      out = `BloomGauge started a pair test${at}.`;
      break;
    case 'network':
      out = `Darkbloom’s network had a problem${seg.at != null ? ` from ${clock(seg.at)}` : ''}; nothing to fix on this Mac.`;
      break;
    case 'woke':
      out =
        'The Mac had just woken up; Darkbloom was reconnecting and loading its model.';
      break;
    case 'idle-unload':
      out = 'No paid work for about an hour, so Darkbloom unloaded the model.';
      break;
    default:
      out = 'Not ready, and nothing BloomGauge recorded explains it.';
  }
  if (seg.held) out += ` BloomGauge held back a restart: ${seg.held}`;
  if (seg.endedBy)
    out += ` Back at ${clock(seg.endedBy.at)} (${eventLabel(seg.endedBy, words.name)}).`;
  return out;
}

/** An activity entry in plain words. */
export function eventLabel(
  e: { kind: string; model: string | null; detail?: string },
  name: (m: string) => string,
) {
  const model = e.model ? name(e.model) : 'the model';
  const detail = (e.detail ?? '').toLowerCase();
  switch (e.kind) {
    case 'switching':
      return detail.startsWith('restoring')
        ? `Restoring ${model}`
        : detail.includes('same model')
          ? `Restarting ${model}`
          : `Switching to ${model}`;
    case 'switched':
      return `${model} ready`;
    case 'recovered':
      return e.model ? `${model} restored` : 'Darkbloom started again';
    case 'failed':
      return `Switch to ${model} failed`;
    case 'switch-deferred':
      return `Switch to ${model} put off`;
    case 'load-failed':
      return `${model} failed to load`;
    case 'stall-probe':
      return 'Work stopped: test request sent';
    case 'stall-nudge':
      return 'Test request to nudge the network';
    case 'stall-restart':
      return `Restarted ${model}: work had stopped`;
    case 'stall-escape':
      return `Moved off ${model}: work had stopped`;
    case 'stall-hold':
      return 'Held off a restart';
    case 'network-outage':
      return 'Darkbloom network problem';
    case 'network-recovered':
      return 'Network problem over';
    case 'keep-loaded':
      return 'Kept the model loaded';
    case 'guardian':
      return 'Keep this Mac earning changed';
    case 'manual-requested':
      return `You picked ${model}`;
    case 'paused':
      return 'Automatic control paused';
    case 'resumed':
      return 'Automatic control resumed';
    case 'started':
      return 'Automatic control turned on';
    case 'combos-started':
      return 'Pair test started';
    case 'combos-completed':
      return 'Pair test finished';
    case 'user-stop':
      return 'You stopped Darkbloom';
    case 'user-resume':
      return 'You started Darkbloom';
    case 'manager':
      return `Loading ${model}`;
    default:
      return e.kind;
  }
}

/** Ready time per selection (a pair counts once), from the timeline. */
export function readyBySelection(detail: DayDetail) {
  const out = new Map<string, number>();
  for (const s of detail.segments)
    if (s.state === 'ready' && s.model)
      out.set(s.model, (out.get(s.model) ?? 0) + hoursOf(s));
  return [...out.entries()]
    .map(([model, hours]) => ({ model, hours }))
    .sort((a, b) => b.hours - a.hours);
}

/** The day's "why" in one line: what ran, the biggest dark stretch and its
 * cause, a short detour's earnings, and quiet ready time. */
export function dayWhy(detail: DayDetail, words: Words) {
  if (!detail.identified)
    return 'BloomGauge doesn’t know this Mac’s Darkbloom account yet, so it can’t explain the day.';
  const { name, money } = words;
  const tz = detail.timezone;
  const parts: string[] = [];
  const ready = readyBySelection(detail);
  const readyHours = ready.reduce((n, r) => n + r.hours, 0);
  if (readyHours < 0.05)
    parts.push(
      detail.today ? 'No model ready yet today' : 'No model was ready',
    );
  else if (ready[0].hours >= 0.6 * readyHours || ready.length === 1)
    parts.push(`Mostly ${name(ready[0].model)}`);
  else parts.push(`${name(ready[0].model)} and ${name(ready[1].model)}`);
  const off = detail.segments.filter((s) => s.state !== 'ready');
  const offHours = off.reduce((n, s) => n + hoursOf(s), 0);
  if (offHours >= 0.25) {
    const byCause = new Map<string, { hours: number; longest: DaySegment }>();
    for (const s of off) {
      const label = causeLabel(s, name);
      const entry = byCause.get(label);
      if (!entry) byCause.set(label, { hours: hoursOf(s), longest: s });
      else {
        entry.hours += hoursOf(s);
        if (hoursOf(s) > hoursOf(entry.longest)) entry.longest = s;
      }
    }
    const [label, top] = [...byCause.entries()].sort(
      (a, b) => b[1].hours - a[1].hours,
    )[0];
    const when = partOfDay(top.longest.start, top.longest.end, tz);
    parts.push(
      top.hours >= 0.9 * offHours
        ? `${duration(offHours)} dark ${when} (${label})`
        : `${duration(top.hours)} dark ${when} (${label}), ${duration(offHours)} in all`,
    );
  }
  const trips = [...detail.excursions].sort((a, b) => b.usd - a.usd);
  for (const x of trips.slice(0, 2))
    parts.push(
      `${name(x.model)} spike ${clockRange(x.start, x.end, tz, words.locale)} earned ${money(x.usd)}`,
    );
  if (!trips.length && ready.length > 1) {
    // A short run of another model (a pick or a move) says where some money came from.
    const home = ready[0].model;
    const detour = detail.segments
      .filter(
        (s) =>
          s.state === 'ready' &&
          s.model &&
          s.model !== home &&
          hoursOf(s) <= 3 &&
          s.usd > 0,
      )
      .sort((a, b) => b.usd - a.usd)[0];
    if (detour)
      parts.push(
        `${name(detour.model!)} ${clockRange(detour.start, detour.end, tz, words.locale)} earned ${money(detour.usd)}`,
      );
  }
  const quiet = detail.quiet.reduce((n, q) => n + hoursOf(q), 0);
  if (quiet >= 1) parts.push(`ready but no paid work for ${duration(quiet)}`);
  if (!detail.covered && detail.uncoveredHours >= 0.1)
    parts.push(
      `earnings record missing for ${duration(detail.uncoveredHours)}`,
    );
  const line = parts.slice(0, 5).join('; ');
  return line.charAt(0).toUpperCase() + line.slice(1) + '.';
}

/** The day against this Mac's typical day (the middle of its last 30 complete
 * days: the tile's own scale). */
export function dayCompare(
  usd: number,
  status: DayDetail['status'] | 'partial',
  tiers: EarningsTiers | null,
  money: Words['money'],
) {
  if (!tiers) return 'Comparisons start after 7 complete days of history.';
  const typical = tiers.green;
  if (status === 'today')
    return `${money(usd)} so far; a typical full day here is ${money(typical)}.`;
  if (status === 'unknown')
    return `Part of this day wasn’t recorded; a typical day here is ${money(typical)}.`;
  if (!(typical > 0)) return `A typical day here is ${money(typical)}.`;
  const pct = Math.round((usd / typical - 1) * 100);
  if (Math.abs(pct) < 3)
    return `About the same as this Mac’s typical day (${money(typical)}).`;
  return `${Math.abs(pct)}% ${pct > 0 ? 'above' : 'below'} this Mac’s typical day (${money(typical)}).`;
}

/** A model's pay per ready hour against its own usual rate, in words. */
export function rateCompare(m: DayModel, money: Words['money']) {
  if (m.usdPerReadyHour == null) return null;
  if (m.typicalUsdPerReadyHour == null) return 'no usual rate yet';
  const ratio = m.usdPerReadyHour / m.typicalUsdPerReadyHour;
  if (!Number.isFinite(ratio))
    return `usually ${money(m.typicalUsdPerReadyHour)}/h`;
  return `${ratio >= 1.1 ? 'above' : ratio <= 0.9 ? 'below' : 'near'} its usual ${money(m.typicalUsdPerReadyHour)}/h`;
}

/** Timeline bar pieces, as percentages of the whole calendar day. */
export function timelineBar(detail: DayDetail) {
  const span = detail.end - detail.start;
  return detail.segments.map((s) => ({
    ...s,
    left: ((s.start - detail.start) / span) * 100,
    width: ((s.end - s.start) / span) * 100,
  }));
}

/** Clock ticks at local midnight, 6 AM, noon and 6 PM (DST days included). */
export function timelineTicks(detail: DayDetail, locale?: string | string[]) {
  const ticks: { at: number; left: number; label: string }[] = [];
  const span = detail.end - detail.start;
  for (let at = detail.start; at <= detail.end; at += 1800) {
    const [hour, minute] = localTime(at, detail.timezone);
    if (hour % 6 !== 0 || minute !== 0) continue;
    if (ticks.length && at - ticks.at(-1)!.at < 3 * 3600) continue;
    ticks.push({
      at,
      left: ((at - detail.start) / span) * 100,
      label: new Intl.DateTimeFormat(locale ?? [], {
        hour: 'numeric',
        timeZone: detail.timezone,
      }).format(new Date(at * 1000)),
    });
  }
  return ticks;
}
