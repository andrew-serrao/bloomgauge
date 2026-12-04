import {
  actionReasons,
  supportCategories,
  supportContexts,
  type ActionReason,
  type SupportIssue,
} from './support-issues';
const statuses = [
  'ok',
  'stale',
  'error',
  'unavailable',
  'missing',
  'loading',
  'idle',
  'waiting',
  'ready',
  'warming',
  'failed',
  'cold',
  'paused',
  'observing',
  'learning',
  'optimizing',
  'switching',
  'unknown',
];
const failures = [
  'startup-command',
  'startup-timeout',
  'readiness-timeout',
  'model-load-error',
  'endpoint-configuration',
  'endpoint-discovery',
  'endpoint-authentication',
  'endpoint-unsafe',
  'warmup-capacity',
  'warmup-response',
  'warmup-rejected',
  'warmup-transport',
  'loaded-model-unconfirmed',
  'cache-permission',
  'cache-command',
  'cache-readings',
  'cache-recovery-limited',
  'readiness-changed',
  'warmup-failed',
  'none',
  'unknown',
];
const recoveries = [
  'none',
  'idle-not-verified',
  'resource-or-identity',
  'provider-changed',
  'restore-not-ready',
  'restored',
  'unknown',
];
const errors = [
  'certificate',
  'authentication',
  'rate_limit',
  'timeout',
  'permission',
  'connection',
  'memory',
  'other',
  'none',
];
const semver = /^(?:\d{1,3}\.\d{1,3}\.\d{1,4}|unknown)$/;
// guardianShadow: the Guardian shadow loop's counts (G11, private builds), codes and counts only
// (native/support_reports.py shadow_field has the same shape).
const shadowCounts = [
  'days',
  'steps',
  'agree',
  'timing',
  'shadowOnly',
  'liveOnly',
  'different',
  'excluded',
];
const shadowKeys = ['v', 'on', ...shadowCounts, 'top', 'p99ms', 'autoOff'];
// cpuP99ms (beta 57): the worst hour's CPU p99 next to p99ms. Optional, as in the Mac app
// (native/support_reports.py SHADOW_OPTIONAL) and on the site, but every Mac whose shadow loop
// has stepped sends it: a check of the 13 keys alone rejected nearly every report preview.
const shadowOptional = ['cpuP99ms'];
const shadowCode = /^[a-z][a-z_]{0,15}(?:\.[a-z][a-z0-9_]{0,23}){0,2}$/;
const count = (value: unknown, maximum = 1_000_000) =>
  Number.isInteger(value) && Number(value) >= 0 && Number(value) <= maximum;
export type ShadowCounts = {
  v: string;
  on: boolean;
  days: number;
  steps: number;
  agree: number;
  timing: number;
  shadowOnly: number;
  liveOnly: number;
  different: number;
  excluded: number;
  top: [string, number][];
  p99ms: number;
  autoOff: boolean;
  cpuP99ms?: number;
};
function validShadow(value: unknown): value is ShadowCounts {
  const cpu =
    !!value &&
    typeof value === 'object' &&
    Object.hasOwn(value, shadowOptional[0]);
  if (!exact(value, cpu ? [...shadowKeys, ...shadowOptional] : shadowKeys))
    return false;
  if (cpu && !count(value.cpuP99ms, 60000)) return false;
  if (typeof value.v !== 'string' || !/^g11\.\d{1,2}$/.test(value.v)) return false;
  if (typeof value.on !== 'boolean' || typeof value.autoOff !== 'boolean')
    return false;
  if (!shadowCounts.every((key) => count(value[key])) || Number(value.days) > 30)
    return false;
  if (!count(value.p99ms, 60000) || !Array.isArray(value.top)) return false;
  if (value.top.length > 5) return false;
  const codes = new Set<string>();
  for (const pair of value.top) {
    if (
      !Array.isArray(pair) ||
      pair.length !== 2 ||
      typeof pair[0] !== 'string' ||
      !shadowCode.test(pair[0]) ||
      codes.has(pair[0]) ||
      !count(pair[1]) ||
      pair[1] < 1
    )
      return false;
    codes.add(pair[0]);
  }
  return true;
}
// updateState: the Mac app's own update (beta 51), why one hasn't installed. Same shape as
// native/update_guard.py NativeUpdateState and native/support_reports.py update_field.
export const updateRefusals = [
  'collector-stopping',
  'model-switch',
  'model-warmup',
  'queued-switch',
  'provider-command',
  'excursion',
  'manager-recovery',
  'trial',
  'update-in-progress',
  'reservation-expired',
  'no-answer',
  'confirm-failed',
  'installer-silent',
  'collector-slow',
  'other',
] as const;
export const appLocations = [
  'applications',
  'disk-image',
  'temporary',
  'elsewhere',
] as const;
const updateStatuses = [
  'idle',
  'checking',
  'update-available',
  'up-to-date',
  'error',
  'blocked',
  'ready-to-install',
  'installing',
];
export type UpdateState = {
  status: string;
  automatic: boolean;
  /** Whole hours a downloaded update has waited; null: none is waiting. */
  waitingHours: number | null;
  lastRefusal: (typeof updateRefusals)[number] | 'none';
  refusals: number;
  location: (typeof appLocations)[number];
};
function validUpdateState(value: unknown): value is UpdateState {
  return (
    exact(value, [
      'status',
      'automatic',
      'waitingHours',
      'lastRefusal',
      'refusals',
      'location',
    ]) &&
    oneOf(value.status, updateStatuses) &&
    typeof value.automatic === 'boolean' &&
    (value.waitingHours === null || count(value.waitingHours, 9999)) &&
    (value.lastRefusal === 'none' ||
      oneOf(value.lastRefusal, updateRefusals)) &&
    count(value.refusals, 100_000) &&
    oneOf(value.location, appLocations)
  );
}
const refusalWords: Record<string, string> = {
  'collector-stopping': 'BloomGauge was closing',
  'model-switch': 'a model switch',
  'model-warmup': 'a model warm-up',
  'queued-switch': 'a queued model switch',
  'provider-command': 'a Darkbloom command',
  excursion: 'a bigger-model trial',
  'manager-recovery': 'a model change settling',
  trial: 'a model test',
  'update-in-progress': 'another update check',
  'reservation-expired': 'an expired safety check',
  'no-answer': 'no answer from the local service',
  'confirm-failed': 'the safety check at restart',
  'installer-silent': 'the installer not starting',
  'collector-slow': 'the local service not stopping in time',
  other: 'another reason',
};
const locationWords: Record<string, string> = {
  applications: 'Runs from Applications',
  'disk-image': 'Runs from the disk image',
  temporary: 'Runs from a temporary copy',
  elsewhere: 'Runs from outside Applications',
};
// updateTiming (beta 57): whole hours since the Mac app last checked for updates, and which of
// its rules holds a waiting update. Same shape as native/update_guard.py timing_field and
// native/support_reports.py timing_field.
export const blockingRules = [
  'launch',
  'settle',
  'idle',
  'front',
  'sheet',
  'busy',
  'none',
] as const;
export type UpdateTiming = {
  /** Whole hours since the last check; null: never checked. */
  hoursSinceCheck: number | null;
  blockingRule: (typeof blockingRules)[number];
};
function validUpdateTiming(value: unknown): value is UpdateTiming {
  return (
    exact(value, ['hoursSinceCheck', 'blockingRule']) &&
    (value.hoursSinceCheck === null || count(value.hoursSinceCheck, 9999)) &&
    oneOf(value.blockingRule, blockingRules)
  );
}
const ruleWords: Record<string, string> = {
  launch: 'BloomGauge just opened',
  settle: 'download settling',
  idle: 'Mac in use',
  front: 'BloomGauge in front',
  sheet: 'a dialog open',
  busy: 'an install starting',
};
/** The report summary's update-check line, in words. */
export function updateTimingLine(t: UpdateTiming): string {
  return [
    t.hoursSinceCheck === null
      ? 'Never checked'
      : `Last checked ${t.hoursSinceCheck} h ago`,
    t.blockingRule === 'none' ? '' : `waiting: ${ruleWords[t.blockingRule]}`,
  ]
    .filter(Boolean)
    .join(' · ');
}
/** The report summary's Updates line, in words. */
export function updateStateLine(u: UpdateState): string {
  const status = u.status.replace(/-/g, ' ');
  const why = refusalWords[u.lastRefusal] ?? 'another reason';
  return [
    status[0].toUpperCase() + status.slice(1),
    u.waitingHours === null ? '' : `waiting ${u.waitingHours} h`,
    `automatic ${u.automatic ? 'on' : 'off'}`,
    u.refusals > 0 ? `held back ${u.refusals}×, last by ${why}` : '',
    locationWords[u.location],
  ]
    .filter(Boolean)
    .join(' · ');
}
// powerSurvey (beta 53): a Mac whose helper found no whole-Mac power key lists the candidate keys
// it does have (key, SMC type, value), so the right one can be added. Same keys and shape as
// native/diagnostics.py power_survey; a test compares the lists.
export const powerSurveyKeys = [
  'PSTR',
  'PDTR',
  'PD0R',
  'PD1R',
  'PSVR',
  'PMVR',
  'PHPC',
  'PPBR',
  'PMVC',
  'PMTR',
  'PCPT',
  'PZD1',
  'PZD2',
] as const;
export type PowerReading = {
  key: (typeof powerSurveyKeys)[number];
  type: string;
  value: number | null;
};
function validPowerSurvey(value: unknown): value is PowerReading[] {
  if (!Array.isArray(value) || value.length > powerSurveyKeys.length)
    return false;
  const seen = new Set<string>();
  for (const row of value) {
    if (
      !exact(row, ['key', 'type', 'value']) ||
      !oneOf(row.key, powerSurveyKeys) ||
      seen.has(row.key as string) ||
      typeof row.type !== 'string' ||
      // 'other': a type name the helper can't pass on (native/diagnostics.py power_survey).
      !(row.type === 'other' || /^[A-Za-z0-9]{1,4}$/.test(row.type)) ||
      !(
        row.value === null ||
        (typeof row.value === 'number' &&
          Number.isFinite(row.value) &&
          Math.abs(row.value) <= 1e6)
      )
    )
      return false;
    seen.add(row.key as string);
  }
  return true;
}
/** The report summary's Power sensor line: each candidate key the Mac has, its type and value. */
export function powerSurveyLine(survey: PowerReading[]): string {
  const rows = survey.map(
    ({ key, type, value }) =>
      `${key} ${value === null ? 'unread' : Number(value.toFixed(2))} (${type})`,
  );
  return [
    'No power reading',
    ...(rows.length ? rows : ['no power keys found']),
  ].join(' · ');
}
// timeline (the diagnostics export on screen here, never the report sent to the site): the
// Manager's event log, newest first, rebuilt by the Mac app from allowlisted fields. The event
// and field names are the ones in native/bloom_events.py. A value is a number or a short plain
// word, never a path, address, account, key or sentence. An older Mac app sends no timeline.
export const timelineEvents: Record<string, readonly string[]> = {
  'mode.change': ['from', 'to', 'why'],
  'pick.received': ['model', 'from', 'confirm', 'req'],
  'pick.done': ['model', 'req', 'status', 'why'],
  'op.step': ['step', 'status'],
  'op.wait': ['step', 'waited', 'running', 'waiting', 'admission'],
  'op.blocked': ['code', 'why', 'action'],
  'op.timeout': ['step', 'waited', 'code'],
  'darkbloom.cmd': ['kind', 'model', 'why', 'result', 'seconds'],
  'service.state': ['loaded', 'disabled', 'admission', 'model'],
  'request.watch': [
    'model',
    'running',
    'waiting',
    'oldest',
    'gpu',
    'finished',
    'admission',
  ],
  'shadow.move': ['from', 'to', 'why', 'gain', 'cost', 'how', 'conf', 'old'],
  'shadow.home': ['model', 'conf', 'agree', 'moves'],
  'nomodel.alert': ['minutes', 'why'],
  'nomodel.clear': ['minutes'],
  'recommend.change': ['model', 'tier', 'home', 'agree'],
  'recommend.hour': ['model', 'serving', 'home', 'agree', 'gain', 'payback'],
  'recommend.follow': ['on'],
  'recommend.move': ['model', 'previous'],
  'recommend.release': ['model'],
  'standard.veto': ['model', 'home', 'why'],
  'manager.decide': ['action', 'from', 'to', 'gate', 'gain', 'weighed', 'quiet'],
  'manager.weigh': ['model', 'pay', 'ratio', 'why'],
  'setup.step': ['step', 'result', 'seconds'],
  'app.action': ['what', 'result', 'seconds'],
  'alert.sent': ['kind', 'where', 'result'],
  'stall.step': ['step', 'model', 'result'],
  'setting.change': ['name', 'result'],
  'control.request': ['what', 'model', 'on', 'from', 'why', 'result'],
  'agent.request': ['what', 'model', 'result'],
  'levels.set': ['result', 'fair', 'good', 'great'],
  'estimate.input': [
    'model',
    'source',
    'window',
    'rate',
    'in',
    'out',
    'inprice',
    'outprice',
    'realize',
    'cents',
  ],
  'estimate.band': ['model', 'low', 'high', 'hours', 'scored'],
  'estimate.shared': ['model', 'live', 'macs', 'loaded', 'hours', 'minutes', 'weight', 'factor'],
  'flag.prompt': ['model', 'ratio', 'minutes'],
  'flag.estgap': ['model', 'ratio', 'minutes'],
  'advice.call': ['kind', 'model', 'other', 'mine', 'theirs', 'chance', 'source', 'held'],
  'advice.grade': ['kind', 'model', 'other', 'result', 'mine', 'theirs', 'net', 'chance'],
  'explore.start': ['model', 'previous', 'mine', 'theirs'],
  'explore.end': ['model', 'previous', 'result', 'minutes'],
  'move.grade': ['kind', 'model', 'other', 'result', 'mine', 'theirs', 'net', 'cost', 'gain', 'source', 'minutes'],
  'manager.choice': ['choice', 'prior', 'model', 'why'],
  'manager.hold': ['model', 'kind', 'minutes', 'count'],
  'sense.shadow': ['model', 'current', 'recommended', 'agree', 'explore', 'weighed'],
  'sense.model': ['model', 'pay', 'base', 'factor', 'load', 'was'],
};
// The fields that name a model. The Mac app writes the report's alias for the model there
// (model-1-Qwen-9B), never its name, so these take that form only.
export const timelineModelFields: Record<string, readonly string[]> = {
  'pick.received': ['model'],
  'pick.done': ['model'],
  'darkbloom.cmd': ['model'],
  'service.state': ['model'],
  'request.watch': ['model'],
  'shadow.move': ['from', 'to'],
  'shadow.home': ['model'],
  'recommend.change': ['model', 'home'],
  'recommend.hour': ['model', 'serving', 'home'],
  'recommend.move': ['model', 'previous'],
  'recommend.release': ['model'],
  'standard.veto': ['model', 'home'],
  'manager.decide': ['from', 'to'],
  'manager.weigh': ['model'],
  'stall.step': ['model'],
  'control.request': ['model'],
  'agent.request': ['model'],
  'estimate.input': ['model'],
  'estimate.band': ['model'],
  'estimate.shared': ['model'],
  'flag.prompt': ['model'],
  'flag.estgap': ['model'],
  'advice.call': ['model', 'other'],
  'advice.grade': ['model', 'other'],
  'explore.start': ['model', 'previous'],
  'explore.end': ['model', 'previous'],
  'move.grade': ['model', 'other'],
  'manager.choice': ['model'],
  'manager.hold': ['model'],
  'sense.shadow': ['model', 'current', 'recommended', 'explore'],
  'sense.model': ['model'],
};
export const timelineMax = 200;
export type TimelineEntry = {
  event: string;
  /** Seconds before the report was made: no clock times, like the rest of the report. */
  ageSeconds: number;
  fields: Record<string, string | number>;
};
// Letters, digits and . _ + - only, starting with a letter or digit, so no address, path, account
// name or sentence can ride along. `ts.net` and a 20-character run of letters and digits (an id
// or a key) are refused whatever surrounds them. A model is only its report alias: model-N, then
// its family and size when known (model-1-Qwen-9B), as native/diagnostics.py writes it.
const timelineWord = /^[A-Za-z0-9][A-Za-z0-9._+-]*$/;
const timelineModel =
  /^model-\d{1,3}(?:-(?:Gemma|GPT-OSS|Qwen|Nemotron|Other))?(?:-\d{1,3}(?:\.\d{1,2})?B)?$/;
function validTimelineValue(
  event: string,
  name: string,
  value: unknown,
): boolean {
  const isModel = (timelineModelFields[event] ?? []).includes(name);
  if (typeof value === 'number')
    return !isModel && Number.isFinite(value) && value >= 0 && value <= 1e9;
  return (
    typeof value === 'string' &&
    value.length <= 64 &&
    (isModel ? timelineModel : timelineWord).test(value) &&
    !/ts\.net/i.test(value) &&
    !/[A-Za-z0-9]{20}/.test(value)
  );
}
function validTimelineEntry(entry: unknown): boolean {
  if (!exact(entry, ['event', 'ageSeconds', 'fields'])) return false;
  const { event, ageSeconds, fields } = entry;
  if (typeof event !== 'string' || !Object.hasOwn(timelineEvents, event))
    return false;
  if (
    typeof ageSeconds !== 'number' ||
    !Number.isFinite(ageSeconds) ||
    ageSeconds < 0 ||
    ageSeconds > 315_576_000
  )
    return false;
  if (!fields || typeof fields !== 'object' || Array.isArray(fields))
    return false;
  return Object.entries(fields).every(
    ([name, value]) =>
      timelineEvents[event].includes(name) &&
      validTimelineValue(event, name, value),
  );
}
/** The export's timeline is optional: absent, or at most 200 events that each pass the checks
 * above. */
export function validTimeline(report: Record<string, unknown>): boolean {
  if (!Object.hasOwn(report, 'timeline')) return true;
  const list = report.timeline;
  return (
    Array.isArray(list) &&
    list.length <= timelineMax &&
    list.every(validTimelineEntry)
  );
}
/** A timeline that fails the checks is left out of the report and the rest is kept, so one
 * unexpected value costs the activity section only, never the whole report. The timeline that
 * is dropped is not shown, saved or shared. */
export function hideBadTimeline<T extends Record<string, unknown>>(
  report: T,
): { report: T; hidden: boolean } {
  if (validTimeline(report)) return { report, hidden: false };
  const rest = { ...report };
  delete rest.timeline;
  return { report: rest, hidden: true };
}
/** The report summary's Activity timeline line, in words. */
export function timelineLine(timeline: readonly unknown[] | undefined): string {
  const count = timeline?.length ?? 0;
  return count === 0 ? 'None yet' : count === 1 ? '1 event' : `${count} events`;
}
type Plain = Record<string, unknown>;
const exact = (value: unknown, keys: string[]): value is Plain =>
  !!value &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.keys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const oneOf = (value: unknown, options: readonly string[]) =>
  typeof value === 'string' && options.includes(value);
export type SupportReport = SupportIssue & {
  schema: 1;
  id: string;
  generatedAt: string;
  appVersion: string;
  surface: 'mac' | 'phone';
  description: string;
  contact: string;
  diagnostics: {
    available: boolean;
    osMajor: number;
    chipFamily: string;
    memoryBand: string;
    providerOnline: boolean | null;
    providerVersion: string;
    optimizerMode: string;
    optimizerStrategy?: string;
    optimizerStatus: string;
    failureCode: string;
    recoveryCode: string;
    sources: { name: string; status: string; error: string }[];
    guardianShadow?: ShadowCounts;
    /** Why the request failed: action reports only (the site rejects it on any other). */
    actionReason?: ActionReason;
    /** The Mac app's own update: why one hasn't installed (beta 51). */
    updateState?: UpdateState;
    /** When it last checked, and what holds a waiting update (beta 57). */
    updateTiming?: UpdateTiming;
    /** A Mac with no power reading: which candidate power keys it has (beta 53). */
    powerSurvey?: PowerReading[];
  } & Partial<ReadinessCodes>;
};
/** Which readiness gate holds (B57, Oct 8; native/support_reports.readiness): six codes, all
 * or none (an older Mac sends none). The site accepts exactly these values. */
export type ReadinessCodes = {
  warmupStatus: (typeof warmupStatuses)[number] | null;
  pendingModel: boolean;
  requestedModel: boolean;
  identityVerified: boolean | null;
  autopilotPhase: (typeof autopilotPhases)[number] | null;
  advertisedCount: (typeof advertisedCounts)[number];
};
export const warmupStatuses = [
  'ready',
  'waiting',
  'warming',
  'cold',
  'failed',
] as const;
export const autopilotPhases = [
  'off',
  'shadow',
  'waiting',
  'paused',
  'active',
  'transitioning',
  'recovering',
  'unknown',
] as const;
export const advertisedCounts = ['0', '1', '2', '3+'] as const;
export const readinessKeys = [
  'warmupStatus',
  'pendingModel',
  'requestedModel',
  'identityVerified',
  'autopilotPhase',
  'advertisedCount',
] as const;
function validReadiness(d: Record<string, unknown>): boolean {
  const present = readinessKeys.filter((key) => Object.hasOwn(d, key));
  if (present.length === 0) return true;
  return (
    present.length === readinessKeys.length &&
    (d.warmupStatus === null || oneOf(d.warmupStatus, warmupStatuses)) &&
    typeof d.pendingModel === 'boolean' &&
    typeof d.requestedModel === 'boolean' &&
    (d.identityVerified === null || typeof d.identityVerified === 'boolean') &&
    (d.autopilotPhase === null || oneOf(d.autopilotPhase, autopilotPhases)) &&
    oneOf(d.advertisedCount, advertisedCounts)
  );
}
export type SupportPreview = { report: SupportReport; reviewToken: string };
export type SupportFields = SupportIssue & {
  description: string;
  contact: string;
};
/** The action reason a report carries: an action issue's own, never another category's. */
const actionReasonOf = (fields: SupportFields) =>
  fields.category === 'action' && oneOf(fields.reason, actionReasons)
    ? fields.reason
    : undefined;
export function validSupportPreview(
  value: unknown,
  fields: SupportFields,
  now = Date.now(),
): value is SupportPreview {
  if (
    !exact(value, ['report', 'reviewToken']) ||
    typeof value.reviewToken !== 'string' ||
    !/^[a-f0-9]{64}$/.test(value.reviewToken)
  )
    return false;
  const r = value.report;
  if (
    !exact(r, [
      'schema',
      'id',
      'generatedAt',
      'appVersion',
      'surface',
      'category',
      'context',
      'description',
      'contact',
      'diagnostics',
    ])
  )
    return false;
  if (
    r.schema !== 1 ||
    typeof r.id !== 'string' ||
    !/^[a-f0-9]{32}$/.test(r.id) ||
    !oneOf(r.category, supportCategories) ||
    !oneOf(r.context, supportContexts) ||
    !oneOf(r.surface, ['mac', 'phone'])
  )
    return false;
  if (
    typeof r.generatedAt !== 'string' ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(
      r.generatedAt,
    )
  )
    return false;
  const at = Date.parse(r.generatedAt);
  if (!Number.isFinite(at) || now - at > 86400000 || at - now > 300000)
    return false;
  if (new Date(at).toISOString().slice(0, 19) !== r.generatedAt.slice(0, 19))
    return false;
  if (
    typeof r.appVersion !== 'string' ||
    !semver.test(r.appVersion) ||
    typeof r.description !== 'string' ||
    [...r.description].length > 2000 ||
    typeof r.contact !== 'string' ||
    [...r.contact].length > 254
  )
    return false;
  if (
    r.category !== fields.category ||
    r.context !== fields.context ||
    r.description !== fields.description ||
    r.contact !== fields.contact
  )
    return false;
  const d = r.diagnostics;
  const keys = [
    'available',
    'osMajor',
    'chipFamily',
    'memoryBand',
    'providerOnline',
    'providerVersion',
    'optimizerMode',
    'optimizerStatus',
    'failureCode',
    'recoveryCode',
    'sources',
  ];
  // optimizerStrategy is newer (beta 43), guardianShadow newer still (the shadow loop's
  // counts, private builds), actionReason (Oct 1, action reports), updateState (beta 51),
  // powerSurvey (beta 53) and updateTiming newest (beta 57): older Macs' previews don't carry them.
  if (!d || typeof d !== 'object' || Array.isArray(d)) return false;
  const optional = [
    'optimizerStrategy',
    'guardianShadow',
    'actionReason',
    'updateState',
    'powerSurvey',
    ...readinessKeys,
    'updateTiming',
  ].filter((key) => Object.hasOwn(d, key));
  if (!exact(d, [...keys, ...optional])) return false;
  if (!validReadiness(d)) return false;
  // Exactly the reason asked for, and only on an action report.
  if (d.actionReason !== actionReasonOf(fields)) return false;
  if (
    'optimizerStrategy' in d &&
    !oneOf(d.optimizerStrategy, ['manager', 'legacy', 'unknown'])
  )
    return false;
  if ('guardianShadow' in d && !validShadow(d.guardianShadow)) return false;
  if ('updateState' in d && !validUpdateState(d.updateState)) return false;
  if ('updateTiming' in d && !validUpdateTiming(d.updateTiming)) return false;
  if ('powerSurvey' in d && !validPowerSurvey(d.powerSurvey)) return false;
  if (
    typeof d.available !== 'boolean' ||
    !Number.isInteger(d.osMajor) ||
    Number(d.osMajor) < 0 ||
    Number(d.osMajor) > 99 ||
    typeof d.chipFamily !== 'string' ||
    !/^(M\d{1,2}( Pro| Max| Ultra)?|Other)$/.test(d.chipFamily)
  )
    return false;
  if (
    !oneOf(d.memoryBand, [
      'up-to-16',
      '17-32',
      '33-64',
      '65-128',
      'over-128',
      'unknown',
    ]) ||
    !(d.providerOnline === null || typeof d.providerOnline === 'boolean') ||
    typeof d.providerVersion !== 'string' ||
    !semver.test(d.providerVersion)
  )
    return false;
  if (
    !oneOf(d.optimizerMode, [
      'observe',
      'week',
      'combo',
      'best',
      'demand',
      'unknown',
    ]) ||
    !oneOf(d.optimizerStatus, statuses) ||
    !oneOf(d.failureCode, failures) ||
    !oneOf(d.recoveryCode, recoveries)
  )
    return false;
  if (
    !Array.isArray(d.sources) ||
    d.sources.length > 3 ||
    !d.sources.every(
      (s) =>
        exact(s, ['name', 'status', 'error']) &&
        oneOf(s.name, ['earnings', 'monitor', 'network']) &&
        oneOf(s.status, statuses) &&
        oneOf(s.error, errors),
    )
  )
    return false;
  if (new Set(d.sources.map((s) => s.name)).size !== d.sources.length)
    return false;
  return new TextEncoder().encode(JSON.stringify(r)).length <= 12288;
}
export function validSupportReceipt(
  value: unknown,
  id: string,
): value is { status: 'sent'; reportId: string } {
  return (
    exact(value, ['status', 'reportId']) &&
    value.status === 'sent' &&
    value.reportId === id
  );
}
export class SupportRequestError extends Error {
  constructor(
    public status:
      | 'unconfirmed'
      | 'busy'
      | 'expired'
      | 'rate_limited'
      | 'unavailable'
      | 'preview_limit'
      | 'mac_only',
  ) {
    super('unconfirmed');
  }
}
/** A send can take two attempts on the Mac (older-site fallback: 2 x 15 s + 1). */
export const SEND_TIMEOUT_MS = 35000;

/** Both response headers and body parsing share one deadline. Only fixed routes. */
export async function supportRequest(
  action: 'preview' | 'send' | 'auto',
  body: unknown,
  signal: AbortSignal,
  timeoutMs = 20000,
): Promise<unknown> {
  const control = new AbortController(),
    cancel = () => control.abort();
  signal.addEventListener('abort', cancel, { once: true });
  if (signal.aborted) control.abort();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        reject(Error('unconfirmed'));
        control.abort();
      }, timeoutMs);
    });
    return await Promise.race([
      (async () => {
        const response = await fetch('/api/support/' + action, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'support',
          },
          body: JSON.stringify(body),
          signal: control.signal,
          cache: 'no-store',
        });
        const text = await response.text();
        if (new TextEncoder().encode(text).length > 16384)
          throw Error('invalid');
        const value: unknown = JSON.parse(text);
        if (!response.ok) {
          const status =
            value && typeof value === 'object' && 'status' in value
              ? value.status
              : null;
          throw new SupportRequestError(
            oneOf(status, [
              'busy',
              'expired',
              'rate_limited',
              'unavailable',
              'preview_limit',
              'mac_only',
            ])
              ? (status as SupportRequestError['status'])
              : 'unconfirmed',
          );
        }
        return value;
      })(),
      deadline,
    ]);
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', cancel);
  }
}

/** One tap: build the same allowlisted report the dialog previews, then send it. Returns the report ID. */
export async function quickSupportReport(
  fields: SupportFields,
  signal: AbortSignal,
  automatic = false,
): Promise<string> {
  // Only the report's own fields go to the Mac app; a prompt's validator name stays here.
  // An action report also says why its request failed (never another category).
  const { category, context, description, contact } = fields;
  const reason = actionReasonOf(fields);
  const request = {
    category,
    context,
    description,
    contact,
    ...(reason ? { actionReason: reason } : {}),
  };
  // Automatic reports are limited by the Mac app, shared across every window.
  const preview = await supportRequest(
    'preview',
    automatic ? { ...request, automatic: true } : request,
    signal,
  );
  if (!validSupportPreview(preview, fields))
    throw new SupportRequestError('unconfirmed');
  const result = await supportRequest(
    'send',
    {
      reportId: preview.report.id,
      reviewToken: preview.reviewToken,
      confirmed: true,
    },
    signal,
    SEND_TIMEOUT_MS,
  );
  if (!validSupportReceipt(result, preview.report.id))
    throw new SupportRequestError('unconfirmed');
  return preview.report.id;
}
export async function readAutoSend(signal: AbortSignal): Promise<boolean> {
  const response = await fetch('/api/support/auto', {
    cache: 'no-store',
    signal,
  });
  const value: unknown = response.ok ? await response.json() : null;
  return (
    !!value &&
    typeof value === 'object' &&
    'autoSend' in value &&
    value.autoSend === true
  );
}
export async function writeAutoSend(
  enabled: boolean,
  signal: AbortSignal,
): Promise<boolean> {
  const value = await supportRequest('auto', { autoSend: enabled }, signal);
  return (
    !!value &&
    typeof value === 'object' &&
    'autoSend' in value &&
    value.autoSend === true
  );
}
