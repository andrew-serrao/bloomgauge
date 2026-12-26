// Help › Activity log: every action BloomGauge took on this Mac, read back from the event log
// (native/bloom_events.py, GET /api/activity/log) and put in plain words. The event and field
// names are the log's; native/test_bloom_events.py and lib/activity-log.test.mjs keep the two in
// step, so a new event or a new word on the Mac side cannot reach this page without a sentence.
import { modelLabel } from './model-label';

export type ActivityFamily = { key: string; label: string };
export type ActivityEvent = {
  /** Seconds since the epoch. */
  at: number;
  event: string;
  kind: string;
  fields: Record<string, string | number>;
};
export type ActivityFeed = {
  keepDays: number;
  /** false: events are kept in memory only (nothing is written to events.log). */
  logging: boolean;
  total: number;
  counts: Record<string, number>;
  families: ActivityFamily[];
  events: ActivityEvent[];
  more: boolean;
};

const isRecord = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const count = (n: unknown): n is number =>
  typeof n === 'number' && Number.isFinite(n) && n >= 0;

function readEvent(value: unknown): ActivityEvent | null {
  if (
    !isRecord(value) ||
    !count(value.at) ||
    typeof value.event !== 'string' ||
    typeof value.kind !== 'string' ||
    !isRecord(value.fields)
  )
    return null;
  const fields: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(value.fields)) {
    if (typeof v === 'string' || count(v)) fields[k] = v;
    else return null;
  }
  return { at: value.at, event: value.event, kind: value.kind, fields };
}

/** The answer when it is whole; null otherwise. A page that is not an object, an event that
 * is not whole, or a family without a label makes the whole answer null: the card then says it
 * could not read the log rather than show half of it. */
export function readActivityFeed(value: unknown): ActivityFeed | null {
  if (!isRecord(value) || value.available !== true) return null;
  if (
    !count(value.keepDays) ||
    typeof value.logging !== 'boolean' ||
    !count(value.total) ||
    !isRecord(value.counts) ||
    !Array.isArray(value.families) ||
    !Array.isArray(value.events) ||
    typeof value.more !== 'boolean'
  )
    return null;
  const counts: Record<string, number> = {};
  for (const [k, v] of Object.entries(value.counts)) {
    if (!count(v)) return null;
    counts[k] = v;
  }
  const families: ActivityFamily[] = [];
  for (const f of value.families) {
    if (
      !isRecord(f) ||
      typeof f.key !== 'string' ||
      typeof f.label !== 'string'
    )
      return null;
    families.push({ key: f.key, label: f.label });
  }
  const events: ActivityEvent[] = [];
  for (const e of value.events) {
    const read = readEvent(e);
    if (!read) return null;
    events.push(read);
  }
  return {
    keepDays: value.keepDays,
    logging: value.logging,
    total: value.total,
    counts,
    families,
    events,
    more: value.more,
  };
}

// -- words -------------------------------------------------------------------------------------
// One sentence-case phrase for every word of every list in native/bloom_events.py, by the list's
// name there. A word the Mac adds before this page knows it reads as itself with spaces for
// hyphens (never a blank), and the contract test fails until it has a phrase.

export const WORDS: Record<string, Record<string, string>> = {
  why: {
    'user-on': 'you turned the Manager on',
    'user-off': 'you turned the Manager off',
    'user-start': 'you started it',
    'user-stop': 'you stopped it',
    'user-restart': 'you restarted it',
    'user-force': 'you forced it',
    pick: 'your pick',
    'pick-done': 'your pick finished',
    'pick-hung': 'your pick, behind a request that never finished',
    'battery-pause': 'paused for power: on battery',
    'user-pause': 'paused by you',
    user: 'you asked for it',
    startup: 'BloomGauge started',
    recovery: 'recovery',
    blocked: 'blocked',
    auto: 'automatic',
    manager: 'the Manager',
    watchdog: 'watchdog',
    stopped: 'Darkbloom was stopped',
    stall: 'stall recovery',
    pair: 'a pair of models',
    idle: 'idle setting',
    takeover: 'takeover',
    home: 'your pick',
    excursion: 'trial of another model',
    'end-excursion': 'trial ended',
    'return-home': 'back to the model it ran',
    'drain-timeout': 'a wait for a request ran out',
    'drain-timeout-20min': 'a wait for a request ran out',
    'no-finish-30min': 'a request never finished',
    'runaway-gemma-20min': 'a Gemma request ran away',
    'readiness-timeout': 'the model took too long to load',
    'operation-interrupted': 'interrupted',
    setup: 'setup',
    autopilot: 'Autopilot',
    other: 'other',
  },
  code: {
    review: 'needs your review',
    timeout: 'timed out',
    'plan-changed': 'the plan changed',
    'provider-changed': 'Darkbloom changed',
    'session-changed': 'the session changed',
    'provider-stopped': 'Darkbloom stopped',
    'start-failed': 'start failed',
    'endpoint-setup': 'endpoint not set up',
    readiness: 'not ready',
    changed: 'changed',
    operation: 'operation',
    verification: 'verification failed',
    interrupted: 'interrupted',
    update: 'update in progress',
    'provider-setup': 'Darkbloom not set up',
    'multi-model': 'several models loaded',
    'provider-status': 'status unreadable',
    identity: 'Mac not recognised',
    'model-scope': 'model not allowed',
    catalog: 'not in the catalog',
    'serving-unavailable': 'serving unavailable',
    'saved-pool': 'saved pool',
    'wider-list': 'wider list',
    autopilot: 'Autopilot is on',
    'darkbloom-0.9.15': 'needs a newer Darkbloom',
    'darkbloom-busy': 'Darkbloom busy',
    'readiness-changed': 'readiness changed',
    'readiness-timeout': 'model took too long to load',
    'work-arrived': 'work arrived',
    'loaded-model-unconfirmed': 'loaded model not confirmed',
    'cache-recovery-limited': 'cache recovery limited',
    'cache-readings': 'cache readings missing',
    'model-load-error': 'model failed to load',
    'class-drought': 'no work for this class',
    drained: 'drained',
    'model-selection': 'model selection',
    'no-plan': 'no plan',
    'not-ready': 'not ready',
    'provider-config': 'Darkbloom config',
    'provider-offline': 'Darkbloom offline',
    unknown: 'unknown',
    other: 'other',
  },
  action: {
    retry: 'retry',
    controller: 'check the Manager',
    configure: 'configure',
    upgrade: 'upgrade Darkbloom',
    manual: 'do it by hand',
    other: 'other',
  },
  step: {
    'turn-on': 'turn on',
    'provider-start': 'start Darkbloom',
    'provider-status': 'read status',
    'provider-busy': 'wait for Darkbloom',
    drain: 'let requests finish',
    readiness: 'wait until ready',
    takeover: 'take over',
    pick: 'pick',
    switch: 'switch',
    restart: 'restart',
    verify: 'verify',
    restore: 'restore',
    idle: 'idle',
    cache: 'clear cache',
    memory: 'free memory',
    other: 'other',
  },
  status: {
    pending: 'pending',
    starting: 'starting',
    waiting: 'waiting',
    active: 'active',
    blocked: 'blocked',
    cancelled: 'cancelled',
    queued: 'queued',
    working: 'working',
    running: 'running',
    started: 'started',
    done: 'done',
    completed: 'completed',
    failed: 'failed',
    recovered: 'recovered',
    unchanged: 'unchanged',
    interrupted: 'interrupted',
    cleared: 'cleared',
    'not-needed': 'not needed',
    other: 'other',
  },
  kind: {
    start: 'Started Darkbloom',
    stop: 'Stopped Darkbloom',
    restart: 'Restarted Darkbloom',
    'restart-force': 'Force-restarted Darkbloom',
    switch: 'Switched model',
    models: 'Changed the model list',
    status: 'Checked Darkbloom’s status',
    'autopilot-on': 'Joined Autopilot',
    'autopilot-off': 'Left Autopilot',
    idle: 'Changed the idle setting',
    login: 'Signed in to Darkbloom',
    logout: 'Signed out of Darkbloom',
    bootstrap: 'Loaded Darkbloom’s launch agent',
    enable: 'Enabled Darkbloom’s launch agent',
    hold: 'Paused Darkbloom (models unloaded, still connected)',
    release: 'Released the pause on Darkbloom',
    'sandbox-pause': 'Paused Sandbox jobs',
    'sandbox-resume': 'Resumed Sandbox jobs',
    'sandbox-setup': 'Ran the Sandbox installer',
    other: 'Sent Darkbloom a command',
  },
  result: {
    ok: 'ok',
    failed: 'failed',
    timeout: 'timed out',
    busy: 'Darkbloom was busy',
    refused: 'not sent',
    'refused-autopilot': 'not sent: Autopilot is on',
    'refused-busy': 'not sent: a request was running',
    'refused-version': 'not sent: Darkbloom is too old',
    cancelled: 'cancelled',
    skipped: 'skipped',
    other: 'other',
  },
  admission: {
    open: 'taking work',
    draining: 'finishing requests',
    closed: 'closed to work',
    unknown: 'unknown',
    other: 'unknown',
  },
  'move-why': {
    'pay-gain': 'better pay',
    stuck: 'stuck',
    errors: 'errors',
    hint: 'a hint',
    other: 'other',
  },
  'nomodel-why': {
    memory: 'a load was refused for memory',
    autopilot: 'Autopilot is on and nothing was loaded',
    other: 'other',
  },
  'veto-why': {
    'no-estimate': 'no expected pay for it or for what runs yet',
    'not-switchable': 'only a rough network estimate',
    'not-ahead': 'not far enough ahead of what runs',
    other: 'other',
  },
  how: { live: 'live switch', restart: 'restart', other: 'other' },
  conf: {
    low: 'low confidence',
    mid: 'medium confidence',
    high: 'high confidence',
    other: 'other',
  },
  tier: {
    own: 'from your recent pay',
    class: 'from Macs like yours',
    network: 'a rough estimate',
    other: 'other',
  },
  old: {
    hold: 'the Manager would hold',
    same: 'the Manager would do the same',
    other: 'other',
  },
  decision: {
    hold: 'Held on the current model',
    excursion: 'Chose to try',
    'end-excursion': 'Ended the trial',
    'return-home': 'Went back to',
    move: 'Moved to the recommended model',
    blocked: 'Could not decide',
    other: 'Decided',
  },
  gate: {
    off: 'the Manager is off',
    paused: 'paused',
    'no-home': 'no model to run yet',
    pinned: 'pinned to a model',
    away: 'you are away from the Mac’s model',
    'daily-limit': 'daily switch limit reached',
    dwell: 'minimum run not over',
    environment: 'the Mac is too hot, low on memory or on battery',
    other: 'other',
  },
  'weigh-why': {
    home: 'the model it runs',
    'not-available': 'not available on this Mac',
    'not-selected': 'not selected',
    pair: 'part of a pair',
    'gemma-pair': 'part of a Gemma pair',
    memory: 'not enough memory',
    blocked: 'blocked',
    'cooling-down': 'cooling down',
    'openrouter-marks-it-degraded': 'marked degraded',
    'no-evidence': 'no evidence yet',
    'no-home-rate': 'no pay for what runs to compare',
    'under-1.5x-home': 'under 1.5× what runs',
    'gain-too-small': 'gain too small',
    'not-enough-checks-yet': 'not enough checks yet',
    'not-ahead-at-every-check': 'not ahead at every check',
    'paid-less-before': 'paid less before',
    'the-gate': 'a gate is closed',
    other: 'other',
  },
  'setup-step': {
    install: 'Installed Darkbloom',
    signin: 'Signed in to Darkbloom',
    signout: 'Signed out of Darkbloom',
    start: 'Started Darkbloom',
    'enrolled-start': 'Started Darkbloom under Autopilot',
    remove: 'Removed Darkbloom',
    other: 'Ran a setup step',
  },
  'app-action': {
    'cache-purge': 'Cleared the file cache',
    restart: 'Restarted BloomGauge',
    'update-install': 'Installed an update',
    other: 'Did something to the app',
  },
  'alert-kind': {
    'earnings-high': 'earnings running high',
    'switch-considered': 'a switch is being considered',
    'model-switched': 'the model was switched',
    problems: 'a problem',
    'demand-spike': 'a demand spike',
    'network-news': 'network news',
    'tiny-requests': 'tiny requests',
    'network-low': 'network demand is low',
    power: 'power',
    offline: 'offline',
    other: 'other',
  },
  where: { mac: 'this Mac', phone: 'your phone', other: 'other' },
  sent: { sent: 'sent', held: 'held back', failed: 'failed', other: 'other' },
  'stall-step': {
    probe: 'Sent a test request',
    restart: 'Restarted the model',
    unstarted: 'Found Darkbloom not started',
    escape: 'Moved to another model',
    hold: 'Held, and told you',
    other: 'Took a stall step',
  },
  setting: {
    'switch-rules': 'Switch rules',
    'switch-rules-week': 'Weekly trial',
    'model-slots': 'Models held at once',
    notifications: 'Notifications',
    'notifications-native': 'Mac notifications',
    'demand-alerts-notifications': 'Demand alerts',
    'browser-view': 'Browser view',
    remote: 'Phone access',
    'nudge-key': 'Nudge key',
    'energy-tariff': 'Electricity rate',
    'guardian-alarm': 'Outside alarm',
    usage: 'Usage sharing',
    'pay-sharing': 'Pay sharing',
    'feature-counts': 'Feature counts',
    'setup-counts': 'Setup counts',
    machines: 'My Macs',
    'pay-levels': 'Pay levels',
    'agent-access': 'Let your agent make changes',
    sandbox: 'Sandbox repair',
    other: 'A setting',
  },
  control: {
    'go-home': 'You sent the Manager back to its model',
    'go-back': 'You pressed Go back now',
    'end-trial': 'You ended the trial',
    'change-model': 'You changed the Manager’s model',
    'set-home': 'You picked the Manager’s model',
    manager: 'You changed the Manager',
    manual: 'You chose Manual',
    'release-pin': 'You let the Manager choose again',
    'keep-current': 'You kept the model that runs',
    'keep-earning': 'You changed Keep earning',
    'keep-loaded': 'You changed Keep my model loaded',
    'battery-pause': 'You changed Pause on battery',
    recheck: 'You asked for a warm-up re-check',
    restart: 'You restarted Darkbloom',
    'force-restart': 'You force-restarted Darkbloom',
    start: 'You started the Manager',
    pause: 'You paused the Manager',
    restore: 'You restored the Manager',
    'update-policy': 'You changed the demand policy',
    'resume-demand': 'You resumed demand switching',
    'update-plan': 'You changed the Manager’s plan',
    follow: 'You changed Run the recommended model',
    explore: 'You changed Let the Manager try new models',
    other: 'You sent the Manager a request',
  },
  'estimate-source': {
    own: 'this Mac’s own history',
    class: 'Macs like this one',
    network: 'the whole network',
    other: 'other',
  },
  'advice-kind': { switch: 'Switch to', stay: 'Stay on', other: 'Call on' },
  'advice-result': { right: 'right', wrong: 'wrong', none: 'can’t grade', other: 'other' },
  'move-kind': {
    recommend: 'Recommended’s move',
    explore: 'Trial',
    rule: 'Rule’s trip',
    trip: 'Trip',
    back: 'Way back',
    other: 'Move',
  },
  choice: {
    best: 'the Manager on the best model',
    pick: 'the Manager on your pick',
    manual: 'Manual',
    paused: 'paused',
    other: 'another way',
  },
  'hold-kind': {
    target: 'held back',
    home: 'retry later',
    pick: 'your pick failed to load',
    other: 'held back',
  },
  'move-source': {
    shared: 'priced on Macs like this one',
    'own-before': 'priced on this Mac’s hours before the move',
    other: 'priced another way',
  },
  'explore-result': {
    kept: 'kept it',
    back: 'went back',
    'no-work': 'no job in 20 min, went back',
    ended: 'ended',
    replaced: 'replaced',
    returned: 'went back',
    other: 'ended',
  },
};

/** The phrase for one word of one list (see WORDS), or the word with spaces for hyphens. */
export function say(list: string, word: unknown): string {
  if (typeof word !== 'string' || !word) return '';
  return WORDS[list]?.[word] ?? word.replace(/-/g, ' ');
}

// -- numbers -----------------------------------------------------------------------------------

const small = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumSignificantDigits: 2,
  maximumSignificantDigits: 2,
});
const cents = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
/** Dollars as the rest of the app writes them (components/dashboard/shared.tsx money): cents for
 * a dime or more, two significant digits below. */
export function usdText(n: number): string {
  return n === 0 || Math.abs(n) >= 0.1 ? cents.format(n) : small.format(n);
}
/** An expected pay the log holds in hundredths of a cent an hour: "$0.0022/h". */
export function payText(hundredthsOfCent: number): string {
  return `${usdText(hundredthsOfCent / 10000)}/h`;
}

/** "41 s", "90 s", "3 min", "2 h 5 min". */
export function secondsText(seconds: number): string {
  if (seconds < 120) return `${Math.round(seconds)} s`;
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
}

// -- one line ------------------------------------------------------------------------------------

export type ActivityLine = {
  /** The sentence. */
  title: string;
  /** Short facts under it, in reading order. */
  meta: string[];
  /** warn: something failed, timed out or was blocked. */
  tone: 'plain' | 'warn';
};

const name = (f: Record<string, string | number>, key: string) =>
  typeof f[key] === 'string' ? modelLabel(f[key] as string) : '';
const num = (f: Record<string, string | number>, key: string) =>
  typeof f[key] === 'number' ? (f[key] as number) : null;
const text = (f: Record<string, string | number>, key: string) =>
  typeof f[key] === 'string' ? (f[key] as string) : '';
const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const BAD = new Set(['failed', 'timeout', 'busy', 'cancelled', 'interrupted']);

/** One event in plain words. Fields an event lacks are left out of the line, never printed as
 * blanks. */
export function describe(e: ActivityEvent): ActivityLine {
  const f = e.fields;
  const meta: string[] = [];
  const push = (s: string | null | undefined) => {
    if (s) meta.push(s);
  };
  let title = '';
  let warn = false;
  switch (e.event) {
    case 'darkbloom.cmd': {
      const kind = text(f, 'kind');
      const model = name(f, 'model');
      title = say('kind', kind || 'other');
      if (
        model &&
        ['start', 'switch', 'restart', 'restart-force'].includes(kind)
      )
        title += kind === 'switch' ? ` to ${model}` : ` on ${model}`;
      const result = text(f, 'result');
      if (result && result !== 'ok') {
        push(say('result', result));
        warn = BAD.has(result) || result.startsWith('refused');
      }
      push(cap(say('why', text(f, 'why'))));
      if (num(f, 'seconds') !== null) push(secondsText(num(f, 'seconds')!));
      break;
    }
    case 'service.state': {
      const loaded = text(f, 'loaded');
      title =
        loaded === 'no'
          ? 'Darkbloom’s launch agent is not loaded'
          : text(f, 'disabled') === 'yes'
            ? 'Darkbloom is switched off in macOS'
            : name(f, 'model')
              ? `Darkbloom is running ${name(f, 'model')}`
              : 'Darkbloom’s state changed';
      warn = loaded === 'no' || text(f, 'disabled') === 'yes';
      push(cap(say('admission', text(f, 'admission'))));
      break;
    }
    case 'pick.received':
      title = `You picked ${name(f, 'model') || 'a model'}`;
      push(text(f, 'from') === 'phone' ? 'from your phone' : 'on the Mac');
      if (text(f, 'confirm') === 'yes') push('confirmed');
      break;
    case 'pick.done': {
      const status = text(f, 'status');
      title = `Your pick of ${name(f, 'model') || 'a model'} ${say('status', status) || 'ended'}`;
      warn = BAD.has(status);
      push(cap(say('why', text(f, 'why'))));
      break;
    }
    case 'mode.change':
      title = `The Manager turned ${text(f, 'to') === 'on' ? 'on' : 'off'}`;
      // "you turned the Manager on" under "The Manager turned on" says it twice.
      if (!['user-on', 'user-off'].includes(text(f, 'why')))
        if (text(f, 'why') !== 'pick-done')
          push(cap(say('why', text(f, 'why'))));
      break;
    case 'manager.decide': {
      const action = text(f, 'action');
      const to = name(f, 'to');
      title = say('decision', action || 'other');
      if (to && ['excursion', 'return-home', 'move'].includes(action))
        title += ` ${to}`;
      else if (action === 'hold' && name(f, 'from'))
        title = `Held on ${name(f, 'from')}`;
      if (action === 'blocked') warn = true;
      push(text(f, 'gate') ? cap(say('gate', text(f, 'gate'))) : null);
      if (num(f, 'gain')) push(`+${num(f, 'gain')}% expected`);
      if (num(f, 'weighed')) push(`${num(f, 'weighed')} models compared`);
      if (text(f, 'quiet') === 'yes') push('last hour paid nothing');
      break;
    }
    // How this Mac runs (native/manager_usage.py) and a failed load's hold (ManagerControl.hold_target).
    case 'manager.choice': {
      const now = text(f, 'choice');
      title = `Now running: ${say('choice', now || 'other')}`;
      if (now === 'pick' && name(f, 'model')) title += ` (${name(f, 'model')})`;
      if (text(f, 'prior')) push(`was ${say('choice', text(f, 'prior'))}`);
      if (text(f, 'why')) push(say('why', text(f, 'why')));
      break;
    }
    case 'manager.hold': {
      const kind = text(f, 'kind');
      title = `${name(f, 'model') || 'A model'} did not load: ${say('hold-kind', kind || 'other')}`;
      warn = true;
      if (num(f, 'minutes')) push(`for ${secondsText(num(f, 'minutes')! * 60)}`);
      if (num(f, 'count')) push(`${num(f, 'count')} in a row`);
      break;
    }
    case 'manager.weigh':
      title = `Compared ${name(f, 'model') || 'a model'}`;
      if (num(f, 'pay') !== null) push(payText(num(f, 'pay')!));
      if (num(f, 'ratio') !== null) push(`${num(f, 'ratio')}% of what runs`);
      push(text(f, 'why') ? cap(say('weigh-why', text(f, 'why'))) : null);
      break;
    case 'op.step':
      title = cap(say('step', text(f, 'step'))) || 'A step';
      if (text(f, 'status')) title += `: ${say('status', text(f, 'status'))}`;
      warn = BAD.has(text(f, 'status')) || text(f, 'status') === 'blocked';
      break;
    case 'op.wait':
      title = `Waiting to ${say('step', text(f, 'step')) || 'continue'}`;
      if (num(f, 'waited') !== null) push(secondsText(num(f, 'waited')!));
      if (num(f, 'running')) push(`${num(f, 'running')} running`);
      if (num(f, 'waiting')) push(`${num(f, 'waiting')} waiting`);
      push(cap(say('admission', text(f, 'admission'))));
      break;
    case 'op.blocked':
      title = `The Manager is blocked: ${say('code', text(f, 'code')) || 'unknown'}`;
      warn = true;
      push(cap(say('why', text(f, 'why'))));
      push(
        text(f, 'action') ? `Next: ${say('action', text(f, 'action'))}` : null,
      );
      break;
    case 'op.timeout':
      title = `Timed out while trying to ${say('step', text(f, 'step')) || 'continue'}`;
      warn = true;
      if (num(f, 'waited') !== null)
        push(`after ${secondsText(num(f, 'waited')!)}`);
      push(cap(say('code', text(f, 'code'))));
      break;
    case 'request.watch':
      title = `Watching a request on ${name(f, 'model') || 'the model'}`;
      if (num(f, 'oldest') !== null)
        push(`oldest ${secondsText(num(f, 'oldest')!)}`);
      if (num(f, 'gpu') !== null) push(`GPU ${num(f, 'gpu')}%`);
      if (num(f, 'running')) push(`${num(f, 'running')} running`);
      if (num(f, 'waiting')) push(`${num(f, 'waiting')} waiting`);
      break;
    case 'stall.step':
      title = say('stall-step', text(f, 'step') || 'other');
      if (name(f, 'model')) title += ` (${name(f, 'model')})`;
      if (text(f, 'result') && text(f, 'result') !== 'ok') {
        push(say('result', text(f, 'result')));
        warn = BAD.has(text(f, 'result'));
      }
      break;
    case 'shadow.move':
      title = `Shadow Manager would move ${name(f, 'from') || 'the model'} to ${name(f, 'to') || 'another'}`;
      push(cap(say('move-why', text(f, 'why'))));
      if (num(f, 'gain')) push(`+${num(f, 'gain')}%`);
      if (text(f, 'how')) push(say('how', text(f, 'how')));
      if (text(f, 'conf')) push(say('conf', text(f, 'conf')));
      break;
    case 'shadow.home':
      title = `Shadow Manager’s pick: ${name(f, 'model') || 'none'}`;
      if (text(f, 'conf')) push(say('conf', text(f, 'conf')));
      break;
    case 'standard.veto':
      title = `Held a switch to ${name(f, 'model') || 'a model'}`;
      push(cap(say('veto-why', text(f, 'why'))));
      if (name(f, 'home')) push(`running ${name(f, 'home')}`);
      break;
    // The Recommended model (native/recommend.py) and the Manager running it.
    case 'recommend.follow':
      title =
        text(f, 'on') === 'yes'
          ? 'You let the Manager run the recommended model'
          : 'The Manager went back to its own model';
      break;
    case 'recommend.move':
      title = `The Manager’s model is now ${name(f, 'model') || 'the recommended one'}`;
      if (name(f, 'previous')) push(`after ${name(f, 'previous')}`);
      break;
    case 'recommend.release':
      title = `The Manager let go of ${name(f, 'model') || 'an old choice'} to run Recommended`;
      break;
    case 'recommend.change':
      title = `Recommended: ${name(f, 'model') || 'none'}`;
      if (text(f, 'tier')) push(say('tier', text(f, 'tier')));
      if (text(f, 'agree') === 'yes') push('same as the Manager’s');
      break;
    case 'recommend.hour':
      title = `Recommended this hour: ${name(f, 'model') || 'none'}`;
      if (num(f, 'gain')) push(`+${num(f, 'gain')}% over what serves`);
      if (num(f, 'payback') !== null)
        push(`a move pays back in ${num(f, 'payback')} min`);
      break;
    case 'setup.step': {
      title = say('setup-step', text(f, 'step') || 'other');
      const result = text(f, 'result');
      if (result && result !== 'ok') {
        push(say('result', result));
        warn = BAD.has(result);
      }
      if (num(f, 'seconds') !== null) push(secondsText(num(f, 'seconds')!));
      break;
    }
    case 'app.action': {
      title = say('app-action', text(f, 'what') || 'other');
      const result = text(f, 'result');
      if (result && result !== 'ok') {
        push(say('result', result));
        warn = BAD.has(result);
      }
      if (num(f, 'seconds') !== null) push(secondsText(num(f, 'seconds')!));
      break;
    }
    case 'nomodel.alert':
      title = 'No model has been loaded';
      warn = true;
      if (num(f, 'minutes') !== null) push(`for ${num(f, 'minutes')} min`);
      if (text(f, 'why')) push(say('nomodel-why', text(f, 'why')));
      break;
    case 'nomodel.clear':
      title = 'A model is loaded again';
      if (num(f, 'minutes') !== null)
        push(`after ${num(f, 'minutes')} min with none`);
      break;
    case 'alert.sent': {
      const sent = text(f, 'result');
      title = `Alert ${say('sent', sent) || 'sent'}: ${say('alert-kind', text(f, 'kind')) || 'other'}`;
      warn = sent === 'failed';
      push(`to ${say('where', text(f, 'where')) || 'this Mac'}`);
      break;
    }
    case 'setting.change': {
      title = `${say('setting', text(f, 'name') || 'other')} saved`;
      const result = text(f, 'result');
      if (result && result !== 'ok') {
        title = `${say('setting', text(f, 'name') || 'other')} could not be saved`;
        warn = true;
      }
      break;
    }
    case 'control.request': {
      const what = text(f, 'what') || 'other';
      const on = text(f, 'on');
      title =
        what === 'manager' && on
          ? `You turned the Manager ${on === 'yes' ? 'on' : 'off'}`
          : say('control', what);
      if (what !== 'manager' && on) title += on === 'yes' ? ': on' : ': off';
      if (name(f, 'model')) push(name(f, 'model'));
      push(text(f, 'from') === 'phone' ? 'from your phone' : 'on the Mac');
      if (text(f, 'why') === 'setup') push('sent by setup');
      const result = text(f, 'result');
      if (result === 'refused') push('not taken');
      else if (result && result !== 'ok') push(say('result', result));
      warn = result === 'refused' || BAD.has(result);
      break;
    }
    case 'agent.request': {
      title = `Your agent asked: ${say('control', text(f, 'what') || 'other')}`;
      if (name(f, 'model')) push(name(f, 'model'));
      const result = text(f, 'result');
      if (result === 'refused') push('not taken');
      else if (result && result !== 'ok') push(say('result', result));
      warn = result === 'refused' || BAD.has(result);
      break;
    }
    case 'levels.set': {
      const set = ['fair', 'good', 'great'].filter((k) => num(f, k) !== null);
      if (text(f, 'result') === 'refused') {
        title = 'Your pay levels could not be saved';
        warn = true;
      } else if (set.length) {
        title = 'You set your pay levels';
        for (const k of set) push(`${cap(k)} ${payText(num(f, k)!)}`);
      } else title = 'You cleared your pay levels';
      break;
    }
    case 'estimate.input':
      title = `Expected pay for ${name(f, 'model') || 'a model'}`;
      push(`from ${say('estimate-source', text(f, 'source')) || 'history'}`);
      if (num(f, 'cents') !== null) push(payText(num(f, 'cents')!));
      if (num(f, 'window') !== null)
        push(`last ${secondsText(num(f, 'window')! * 60)}`);
      if (num(f, 'rate') !== null)
        push(`${(num(f, 'rate')! / 100).toFixed(1)} requests/h`);
      if (num(f, 'in') !== null && num(f, 'out') !== null)
        push(`${num(f, 'in')} in, ${num(f, 'out')} out tokens`);
      if (num(f, 'realize') !== null)
        push(`paid ${num(f, 'realize')}% of list`);
      break;
    case 'estimate.band':
      title = `Pay range for ${name(f, 'model') || 'a model'}`;
      if (num(f, 'low') !== null && num(f, 'high') !== null)
        push(`${payText(num(f, 'low')!)} to ${payText(num(f, 'high')!)}`);
      if (num(f, 'hours') !== null)
        push(`holds ${num(f, 'hours')} h 8 times in 10`);
      break;
    case 'estimate.shared': {
      // Which Macs like yours figure an estimate stood on (native/expected_pay.py shared_inputs).
      const weight = num(f, 'weight');
      title = `Macs like yours behind ${name(f, 'model') || 'a model'}’s estimate`;
      if (weight !== null) push(weight >= 100 ? 'the whole estimate' : `${weight}% of the estimate`);
      if (text(f, 'live') === 'yes') push('newest part their last 60 minutes');
      if (num(f, 'macs') !== null) push(`at least ${num(f, 'macs')} Mac${num(f, 'macs') === 1 ? '' : 's'} an hour`);
      if (num(f, 'loaded') !== null) push(`${secondsText(num(f, 'loaded')! * 60)} loaded over ${num(f, 'hours') ?? '?'} part(s)`);
      if (num(f, 'minutes') !== null) push(`newest ended ${secondsText(num(f, 'minutes')! * 60)} before`);
      if (num(f, 'factor') !== null) push(`this Mac’s factor ${num(f, 'factor')}%`);
      break;
    }
    case 'flag.prompt':
      title = `Prompt sizes on ${name(f, 'model') || 'a model'} differ from the network’s`;
      if (num(f, 'ratio') !== null)
        push(`${num(f, 'ratio')}% of the network’s`);
      if (num(f, 'minutes') !== null)
        push(`for ${secondsText(num(f, 'minutes')! * 60)}`);
      warn = true;
      break;
    case 'advice.call':
    case 'advice.grade': {
      // The advisor's call (native/advice.py) and, 4 h later, how it turned out.
      const model = name(f, 'model') || 'a model';
      const call = `${say('advice-kind', text(f, 'kind')) || 'Call on'} ${model}`;
      const result = text(f, 'result');
      title =
        e.event === 'advice.call'
          ? `Advisor: ${call}`
          : `Advisor graded “${call}”: ${say('advice-result', result) || 'pending'}`;
      if (num(f, 'mine') !== null) push(`${model} ${payText(num(f, 'mine')!)}`);
      if (num(f, 'theirs') !== null) push(`${name(f, 'other') || 'the other'} ${payText(num(f, 'theirs')!)}`);
      if (num(f, 'net') !== null)
        push(`net ${result === 'wrong' ? '−' : '+'}${usdText(num(f, 'net')! / 10000)}`);
      if (num(f, 'chance') !== null) push(`${Math.round(num(f, 'chance')! / 10)} in 10`);
      if (text(f, 'held') === 'yes') push('advice only (Your pick)');
      warn = result === 'wrong';
      break;
    }
    case 'explore.start':
      // The Manager's own one-hour trial of a model with no real pay behind it (native/explore.py).
      title = `The Manager is trying ${name(f, 'model') || 'a new model'} for an hour`;
      if (name(f, 'previous')) push(`from ${name(f, 'previous')}`);
      if (num(f, 'mine') !== null) push(`estimate ${payText(num(f, 'mine')!)}`);
      if (num(f, 'theirs') !== null) push(`${name(f, 'previous') || 'before'} ${payText(num(f, 'theirs')!)}`);
      break;
    case 'explore.end':
      title = `Trial of ${name(f, 'model') || 'a new model'}: ${say('explore-result', text(f, 'result')) || 'ended'}`;
      if (num(f, 'minutes') !== null) push(`after ${secondsText(num(f, 'minutes')! * 60)}`);
      break;
    case 'move.grade': {
      // A real automatic move, graded on paid figures 2 h after it (native/move_grade.py). Log only.
      const result = text(f, 'result');
      const moved = `${say('move-kind', text(f, 'kind')) || 'Move'} to ${name(f, 'model') || 'a model'}`;
      title = `Move graded: ${moved} ${result === 'right' ? 'paid back its cost' : result === 'wrong' ? 'did not pay back its cost' : 'can’t be graded'}`;
      if (name(f, 'other')) push(`from ${name(f, 'other')}`);
      if (num(f, 'mine') !== null) push(`paid ${payText(num(f, 'mine')!)} over 2 h`);
      if (num(f, 'theirs') !== null) {
        const how = say('move-source', text(f, 'source'));
        push(`staying ${payText(num(f, 'theirs')!)}${how ? ` (${how})` : ''}`);
      }
      if (num(f, 'cost') !== null) push(`estimated cost ${usdText(num(f, 'cost')! / 10000)}`);
      if (num(f, 'net') !== null)
        push(`net ${result === 'wrong' ? '−' : '+'}${usdText(num(f, 'net')! / 10000)}`);
      break;
    }
    case 'sense.shadow':
      // Shadow only (native/live_sense.py): what re-ranking on live load would run. Moves nothing.
      title = `Live-load check would run ${name(f, 'model') || 'nothing'}`;
      if (text(f, 'agree')) push(text(f, 'agree') === 'yes' ? 'same as Recommended' : `Recommended: ${name(f, 'recommended') || 'none'}`);
      if (name(f, 'explore')) push(`would try ${name(f, 'explore')}`);
      push('test only, switches nothing');
      break;
    case 'sense.model':
      title = `Live-load figure for ${name(f, 'model') || 'a model'}`;
      if (num(f, 'pay') !== null) push(payText(num(f, 'pay')!));
      if (num(f, 'base') !== null) push(`expected ${payText(num(f, 'base')!)}`);
      if (num(f, 'factor') !== null) push(`load x${(num(f, 'factor')! / 100).toFixed(2)}`);
      break;
    case 'flag.estgap':
      title = `Two pay estimates for ${name(f, 'model') || 'a model'} disagree`;
      if (num(f, 'ratio') !== null)
        push(`request-based is ${num(f, 'ratio')}% of token-based`);
      if (num(f, 'minutes') !== null)
        push(`for ${secondsText(num(f, 'minutes')! * 60)}`);
      warn = true;
      break;
    default:
      title = e.event.replace(/[._]/g, ' ');
  }
  return { title, meta, tone: warn ? 'warn' : 'plain' };
}

// -- times -------------------------------------------------------------------------------------

const clock = new Intl.DateTimeFormat(undefined, {
  hour: 'numeric',
  minute: '2-digit',
});
const dayName = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  month: 'short',
  day: 'numeric',
});
const dayKey = (at: number) => {
  const d = new Date(at * 1000);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

/** "10:42 AM". */
export function timeText(at: number): string {
  return clock.format(new Date(at * 1000));
}
/** "Today", "Yesterday" or "Mon, Oct 26": the heading over a day's lines. */
export function dayText(at: number, now: number): string {
  if (dayKey(at) === dayKey(now)) return 'Today';
  if (dayKey(at) === dayKey(now - 86400)) return 'Yesterday';
  return dayName.format(new Date(at * 1000));
}

export type ActivityDay = {
  key: string;
  heading: string;
  events: ActivityEvent[];
};
/** The events (newest first) under their day headings, in the same order. */
export function byDay(
  events: readonly ActivityEvent[],
  now: number,
): ActivityDay[] {
  const days: ActivityDay[] = [];
  for (const e of events) {
    const key = dayKey(e.at);
    const last = days[days.length - 1];
    if (last && last.key === key) last.events.push(e);
    else days.push({ key, heading: dayText(e.at, now), events: [e] });
  }
  return days;
}
