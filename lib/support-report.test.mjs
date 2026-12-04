import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

// Load the actual TypeScript without a build or application/browser startup.
// A unique URL gives each store test independent module state and boot time.
let revision = 0;
const source = async (name) => readFile(new URL(name, import.meta.url), 'utf8');
const moduleUrl = (code) =>
  'data:text/javascript;base64,' +
  Buffer.from(code).toString('base64') +
  '#' +
  revision++;
const compile = (code) =>
  ts.transpileModule(code, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.ESNext,
    },
  }).outputText;
const issuesCode = compile(await source('support-issues.ts'));
const reportCode = compile(await source('support-report.ts'));
const issuesUrl = moduleUrl(issuesCode);
const {
  readinessKeys,
  warmupStatuses,
  autopilotPhases,
  advertisedCounts,
  powerSurveyKeys,
  powerSurveyLine,
  hideBadTimeline,
  timelineEvents,
  timelineLine,
  timelineModelFields,
  updateStateLine,
  updateTimingLine,
  validSupportPreview,
  validSupportReceipt,
  validTimeline,
  supportRequest,
  SupportRequestError,
  quickSupportReport,
  readAutoSend,
  writeAutoSend,
} = await import(
  moduleUrl(
    reportCode.replace(
      /(['"])\.\/support-issues\1/g,
      JSON.stringify(issuesUrl),
    ),
  )
);
const NOW = Date.parse('2026-09-20T12:00:00.000Z');
const DAY = 86400000;
const STORAGE = 'bloom-support-prompts-v1';
const fields = () => ({
  category: 'manual',
  context: 'help',
  description: '',
  contact: '',
});
function preview(input = fields()) {
  return {
    report: {
      schema: 1,
      id: '0123456789abcdef0123456789abcdef',
      generatedAt: new Date(NOW).toISOString(),
      appVersion: '1.36.8',
      surface: 'mac',
      ...input,
      diagnostics: {
        available: true,
        osMajor: 26,
        chipFamily: 'M4 Max',
        memoryBand: '65-128',
        providerOnline: true,
        providerVersion: '0.7.1',
        optimizerMode: 'observe',
        optimizerStatus: 'ready',
        failureCode: 'none',
        recoveryCode: 'none',
        sources: [
          { name: 'earnings', status: 'ok', error: 'none' },
          { name: 'monitor', status: 'ready', error: 'none' },
          { name: 'network', status: 'stale', error: 'timeout' },
        ],
      },
    },
    reviewToken: 'ab'.repeat(32),
  };
}
function setAt(value, path, replacement) {
  const keys = path.split('.');
  let target = value;
  for (const key of keys.slice(0, -1)) target = target[key];
  target[keys.at(-1)] = replacement;
}
async function store(t, initial = {}) {
  let now = NOW;
  const saved = new Map(Object.entries(initial));
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (key) => saved.get(key) ?? null,
      setItem: (key, value) => saved.set(key, String(value)),
    },
  });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  });
  t.mock.method(Date, 'now', () => now);
  const load = () => import(moduleUrl(issuesCode));
  return {
    api: await load(),
    reload: load,
    saved,
    advance: (ms) => {
      now += ms;
    },
    setTime: (value) => {
      now = value;
    },
  };
}
function fakeFetch(t, implementation) {
  t.mock.method(globalThis, 'fetch', implementation);
}

test('accepts minimal reports, both surfaces, explicit user text and unavailable diagnostics', () => {
  for (const surface of ['mac', 'phone']) {
    const input = {
      ...fields(),
      description: 'I saw <b>this</b>\nPlease inspect.',
      contact: '@my-handle',
    };
    const value = preview(input);
    value.report.surface = surface;
    assert.equal(validSupportPreview(value, input, NOW), true);
  }
  const value = preview();
  Object.assign(value.report.diagnostics, {
    available: false,
    osMajor: 0,
    chipFamily: 'Other',
    memoryBand: 'unknown',
    providerOnline: null,
    providerVersion: 'unknown',
    optimizerMode: 'unknown',
    optimizerStatus: 'unknown',
    failureCode: 'unknown',
    recoveryCode: 'unknown',
    sources: [],
  });
  assert.equal(validSupportPreview(value, fields(), NOW), true);
});

test('accepts the optional optimizer strategy and rejects unknown values', () => {
  for (const strategy of ['manager', 'legacy', 'unknown']) {
    const value = preview();
    value.report.diagnostics.optimizerStrategy = strategy;
    assert.equal(validSupportPreview(value, fields(), NOW), true, strategy);
  }
  for (const strategy of ['clever', '', null, 1]) {
    const value = preview();
    value.report.diagnostics.optimizerStrategy = strategy;
    assert.equal(validSupportPreview(value, fields(), NOW), false, String(strategy));
  }
});
const shadow = () => ({
  v: 'g11.1',
  on: true,
  days: 3,
  steps: 17280,
  agree: 4,
  timing: 1,
  shadowOnly: 2,
  liveOnly: 1,
  different: 0,
  excluded: 5,
  top: [
    ['health.dark', 2],
    ['gate.outage', 1],
  ],
  p99ms: 12,
  autoOff: false,
});
test('accepts the optional shadow-loop counts, with or without the strategy', () => {
  for (const strategy of [undefined, 'manager']) {
    const value = preview();
    if (strategy) value.report.diagnostics.optimizerStrategy = strategy;
    value.report.diagnostics.guardianShadow = shadow();
    assert.equal(validSupportPreview(value, fields(), NOW), true, String(strategy));
  }
  const empty = preview();
  empty.report.diagnostics.guardianShadow = { ...shadow(), top: [], steps: 0 };
  assert.equal(validSupportPreview(empty, fields(), NOW), true);
});
test('rejects shadow-loop counts of any other shape: codes and counts only', () => {
  for (const [name, change] of [
    ['extra key', (s) => (s.model = 'gemma-4-26b')],
    ['missing key', (s) => delete s.p99ms],
    ['version', (s) => (s.v = 'g12')],
    ['negative', (s) => (s.agree = -1)],
    ['fraction', (s) => (s.steps = 1.5)],
    ['too many days', (s) => (s.days = 31)],
    ['huge count', (s) => (s.liveOnly = 1_000_001)],
    ['slow', (s) => (s.p99ms = 60001)],
    ['on as text', (s) => (s.on = 'yes')],
    ['six codes', (s) => (s.top = 'abcdef'.split('').map((c) => ['health.' + c, 1]))],
    ['a path', (s) => (s.top = [['/Users/person/.darkbloom', 1]])],
    ['an id', (s) => (s.top = [['Provider-1F2E', 1]])],
    ['zero count', (s) => (s.top = [['health.dark', 0]])],
    ['duplicate', (s) => (s.top = [['health.dark', 1], ['health.dark', 2]])],
    ['not a pair', (s) => (s.top = [['health.dark']])],
  ]) {
    const value = preview();
    const counts = shadow();
    change(counts);
    value.report.diagnostics.guardianShadow = counts;
    assert.equal(validSupportPreview(value, fields(), NOW), false, name);
  }
});
test('accepts the shadow loop CPU p99 (beta 57), the one optional key the Mac adds to the counts', () => {
  for (const cpu of [0, 3, 60000]) {
    const value = preview();
    value.report.diagnostics.guardianShadow = { ...shadow(), cpuP99ms: cpu };
    assert.equal(validSupportPreview(value, fields(), NOW), true, String(cpu));
  }
  // With the other optional fields too, as a Mac with everything on sends it.
  const all = preview();
  Object.assign(all.report.diagnostics, {
    optimizerStrategy: 'manager',
    guardianShadow: { ...shadow(), cpuP99ms: 2 },
  });
  assert.equal(validSupportPreview(all, fields(), NOW), true);
});
test('rejects a shadow CPU p99 that is not a whole number of ms up to 60000, or next to a wrong key set', () => {
  for (const [name, change] of [
    ['negative', (s) => (s.cpuP99ms = -1)],
    ['slow', (s) => (s.cpuP99ms = 60001)],
    ['fraction', (s) => (s.cpuP99ms = 1.5)],
    ['text', (s) => (s.cpuP99ms = '3')],
    ['null', (s) => (s.cpuP99ms = null)],
    ['not a number', (s) => (s.cpuP99ms = NaN)],
    ['extra key beside it', (s) => ((s.cpuP99ms = 3), (s.model = 'gemma-4-26b'))],
    ['another key instead of a required one', (s) => ((s.cpuP99ms = 3), delete s.p99ms, (s.model = 'x'))],
    ['two optional keys', (s) => ((s.cpuP99ms = 3), (s.cpuP50ms = 1))],
  ]) {
    const value = preview();
    const counts = shadow();
    change(counts);
    value.report.diagnostics.guardianShadow = counts;
    assert.equal(validSupportPreview(value, fields(), NOW), false, name);
  }
});
const updateState = () => ({
  status: 'ready-to-install',
  automatic: true,
  waitingHours: 31,
  lastRefusal: 'model-switch',
  refusals: 12,
  location: 'applications',
});
test('accepts the optional update state, alone or with the other optional fields', () => {
  const value = preview();
  value.report.diagnostics.updateState = updateState();
  assert.equal(validSupportPreview(value, fields(), NOW), true);
  const all = preview();
  Object.assign(all.report.diagnostics, {
    optimizerStrategy: 'manager',
    guardianShadow: shadow(),
    updateState: {
      ...updateState(),
      status: 'up-to-date',
      waitingHours: null,
      lastRefusal: 'none',
      refusals: 0,
      location: 'disk-image',
    },
  });
  assert.equal(validSupportPreview(all, fields(), NOW), true);
});
test('rejects an update state of any other shape: codes and counts only', () => {
  for (const [name, change] of [
    ['extra key', (u) => (u.version = '1.36.69')],
    ['missing key', (u) => delete u.location],
    ['status', (u) => (u.status = 'downloading')],
    ['automatic as text', (u) => (u.automatic = 'yes')],
    ['negative hours', (u) => (u.waitingHours = -1)],
    ['fractional hours', (u) => (u.waitingHours = 1.5)],
    ['too many hours', (u) => (u.waitingHours = 10000)],
    ['free-text refusal', (u) => (u.lastRefusal = 'BloomGauge was switching')],
    ['null refusal', (u) => (u.lastRefusal = null)],
    ['huge count', (u) => (u.refusals = 100001)],
    ['a path', (u) => (u.location = '/Volumes/BloomGauge')],
  ]) {
    const value = preview();
    const state = updateState();
    change(state);
    value.report.diagnostics.updateState = state;
    assert.equal(validSupportPreview(value, fields(), NOW), false, name);
  }
});
test('accepts the optional update timing (beta 57) and only its exact shape', () => {
  const value = preview();
  value.report.diagnostics.updateState = updateState();
  value.report.diagnostics.updateTiming = { hoursSinceCheck: 34, blockingRule: 'idle' };
  assert.equal(validSupportPreview(value, fields(), NOW), true);
  const never = preview();
  never.report.diagnostics.updateTiming = { hoursSinceCheck: null, blockingRule: 'none' };
  assert.equal(validSupportPreview(never, fields(), NOW), true);
  for (const [name, timing] of [
    ['extra key', { hoursSinceCheck: 1, blockingRule: 'idle', version: '1.36.80' }],
    ['missing key', { hoursSinceCheck: 1 }],
    ['negative hours', { hoursSinceCheck: -1, blockingRule: 'idle' }],
    ['fractional hours', { hoursSinceCheck: 1.5, blockingRule: 'idle' }],
    ['too many hours', { hoursSinceCheck: 10000, blockingRule: 'idle' }],
    ['free-text rule', { hoursSinceCheck: 1, blockingRule: 'the cache dialog' }],
    ['null rule', { hoursSinceCheck: 1, blockingRule: null }],
  ]) {
    const bad = preview();
    bad.report.diagnostics.updateTiming = timing;
    assert.equal(validSupportPreview(bad, fields(), NOW), false, name);
  }
});
test('the update timing line in plain words', () => {
  assert.equal(
    updateTimingLine({ hoursSinceCheck: 34, blockingRule: 'idle' }),
    'Last checked 34 h ago · waiting: Mac in use',
  );
  assert.equal(
    updateTimingLine({ hoursSinceCheck: null, blockingRule: 'none' }),
    'Never checked',
  );
  for (const rule of ['launch', 'settle', 'idle', 'front', 'sheet', 'busy']) {
    const line = updateTimingLine({ hoursSinceCheck: 0, blockingRule: rule });
    assert.match(line, /^Last checked 0 h ago · waiting: \S/, rule);
    assert.doesNotMatch(line, /undefined|optimizer|Terminal/i, rule);
  }
});
test('the update line says how long, why and where in plain words', () => {
  assert.equal(
    updateStateLine(updateState()),
    'Ready to install · waiting 31 h · automatic on · held back 12×, last by a model switch · Runs from Applications',
  );
  assert.equal(
    updateStateLine({
      ...updateState(),
      status: 'up-to-date',
      automatic: false,
      waitingHours: null,
      lastRefusal: 'none',
      refusals: 0,
      location: 'disk-image',
    }),
    'Up to date · automatic off · Runs from the disk image',
  );
});
const survey = () => [
  { key: 'PSTR', type: 'flt', value: 0 },
  { key: 'PDTR', type: 'flt', value: 0 },
  { key: 'PD0R', type: 'ui32', value: 12.5 },
  { key: 'PZD1', type: 'ioft', value: null },
];
test('accepts the optional power-key survey, alone, empty, full or with the other optional fields', () => {
  const value = preview();
  value.report.diagnostics.powerSurvey = survey();
  assert.equal(validSupportPreview(value, fields(), NOW), true);
  const empty = preview();
  empty.report.diagnostics.powerSurvey = [];
  assert.equal(validSupportPreview(empty, fields(), NOW), true);
  const full = preview();
  full.report.diagnostics.powerSurvey = powerSurveyKeys.map((key) => ({
    key,
    type: 'sp78',
    value: -123456.5,
  }));
  assert.equal(validSupportPreview(full, fields(), NOW), true);
  const all = preview();
  Object.assign(all.report.diagnostics, {
    optimizerStrategy: 'manager',
    guardianShadow: shadow(),
    updateState: updateState(),
    powerSurvey: survey(),
  });
  assert.equal(validSupportPreview(all, fields(), NOW), true);
});
test('accepts the type "other" the helper sends for a type name it cannot pass on', () => {
  const value = preview();
  value.report.diagnostics.powerSurvey = [
    { key: 'PSTR', type: 'other', value: 1.5 },
    { key: 'PD0R', type: 'flt', value: null },
  ];
  assert.equal(validSupportPreview(value, fields(), NOW), true);
  for (const type of ['Other', 'OTHER', 'others', 'other ']) {
    const bad = preview();
    bad.report.diagnostics.powerSurvey = [{ key: 'PSTR', type, value: 1 }];
    assert.equal(validSupportPreview(bad, fields(), NOW), false, type);
  }
});
test('rejects a power-key survey of any other shape: known keys, plain types, numbers only', () => {
  const rows = (change) => {
    const list = survey();
    change(list);
    return list;
  };
  for (const [name, list] of [
    ['not a list', { PSTR: 1 }],
    ['text', '/Users/person'],
    ['too many rows', Array(14).fill(survey()[0])],
    ['unknown key', rows((l) => (l[0].key = 'TC0P'))],
    ['free-text key', rows((l) => (l[0].key = '/Users/person'))],
    ['duplicate key', rows((l) => (l[1].key = 'PSTR'))],
    ['extra field', rows((l) => (l[0].name = 'System Total'))],
    ['missing value', rows((l) => delete l[0].value)],
    ['missing type', rows((l) => delete l[0].type)],
    ['long type', rows((l) => (l[0].type = 'float'))],
    ['empty type', rows((l) => (l[0].type = ''))],
    ['type with a slash', rows((l) => (l[0].type = 'a/b'))],
    ['type as number', rows((l) => (l[0].type = 7))],
    ['value as text', rows((l) => (l[0].value = '12'))],
    ['value too large', rows((l) => (l[0].value = 1e6 + 1))],
    ['value too small', rows((l) => (l[0].value = -1e6 - 1))],
    ['row as text', rows((l) => (l[0] = 'PSTR'))],
    ['null row', rows((l) => (l[0] = null))],
  ]) {
    const value = preview();
    value.report.diagnostics.powerSurvey = list;
    assert.equal(validSupportPreview(value, fields(), NOW), false, name);
  }
});
test('the survey line lists each key with its type and value in plain words', () => {
  assert.equal(
    powerSurveyLine(survey()),
    'No power reading · PSTR 0 (flt) · PDTR 0 (flt) · PD0R 12.5 (ui32) · PZD1 unread (ioft)',
  );
  assert.equal(
    powerSurveyLine([{ key: 'PPBR', type: 'flt', value: 3.14159 }]),
    'No power reading · PPBR 3.14 (flt)',
  );
  assert.equal(powerSurveyLine([]), 'No power reading · no power keys found');
});
test('the survey keys match the Mac app backend and the helper', async () => {
  const python = await source('../native/diagnostics.py');
  const block = python.match(/^POWER_SURVEY_KEYS = \(([^)]*)\)/m)[1];
  assert.deepEqual(
    [...block.matchAll(/'(\w{4})'/g)].map((m) => m[1]),
    [...powerSurveyKeys],
  );
});
// The Mac app's own Python builds the preview this page checks (native/support_reports.py). Run
// the real code with every optional field it can add: a field it gains that this check hasn't
// learned then fails here, not in somebody's Review report. (cpuP99ms did: beta 57 sent it with
// every shadow count, this check wanted the old 13 keys, and every Review report ended in "Could
// not prepare a private preview" with the Mac answering 200.)
const MAC_PREVIEW = `
import copy, json, sys
sys.path.insert(0, 'native')
import support_reports as r

request = json.load(sys.stdin)
shadow = {
    'v': 'g11.1', 'on': True, 'days': 3, 'steps': 17280, 'agree': 4, 'timing': 1,
    'shadowOnly': 2, 'liveOnly': 1, 'different': 0, 'excluded': 5,
    'top': [['health.dark', 2], ['gate.outage', 1]], 'p99ms': 12, 'autoOff': False,
}
shadow.update({key: 7 for key in r.SHADOW_OPTIONAL})
update = {'status': 'ready-to-install', 'automatic': True, 'waitingHours': 31,
          'lastRefusal': 'model-switch', 'refusals': 12, 'location': 'applications'}
timing = {'hoursSinceCheck': 5, 'blockingRule': 'idle'}
captured = {
    'app': {'version': '1.61.0', 'macOS': '26.0.1'},
    'hardware': {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48, 'powerSurvey': [
        {'key': 'PSTR', 'type': 'flt', 'value': 0.0},
        {'key': 'PD0R', 'type': '\\u0001bad', 'value': 12.5},
        {'key': 'PZD1', 'type': 'ioft', 'value': None},
    ]},
    'provider': {'online': True, 'version': '0.9.22', 'selectedModelCount': 4},
    'optimizer': {
        'mode': 'demand', 'strategy': 'manager', 'status': 'warming',
        'warmupStatus': 'ready', 'warmupCurrentSession': True, 'pendingCommand': True,
        'requestedModel': 'x', 'identityVerified': True, 'identityCurrentSession': True,
        'autopilotPhase': 'shadow',
        'lastSwitchFailure': {'code': 'readiness-timeout', 'recoveryCode': 'idle-not-verified'},
    },
    'sources': {
        'earnings': {'status': 'error', 'errorCategory': 'authentication'},
        'monitor': {'status': 'ok', 'errorCategory': None},
        'network': {'status': 'stale'},
    },
    # The export's own section (native/diagnostics.py); the report sent to the site must not carry it.
    'timeline': [
        {'event': 'mode.change', 'ageSeconds': 42, 'fields': {'from': 'on', 'to': 'off', 'why': 'user-off'}},
    ],
}

def reports(full):
    return r.SupportReports(
        None,
        transport=lambda *args: (200, {}),
        capture=lambda remote: copy.deepcopy(captured if full else {}),
        shadow=lambda: copy.deepcopy(shadow) if full else None,
        updates=lambda: dict(update) if full else None,
        update_timing=lambda: dict(timing) if full else None,
    )

out = {'full': reports(True).preview(request, False), 'phone': reports(True).preview(request, True),
       'plain': reports(False).preview({k: v for k, v in request.items() if k != 'actionReason'}, False)}
fields = out['full']['report']['diagnostics']
missing = [k for k in r.OPTIONAL if k not in fields]
if missing:
    sys.exit('This sample must carry every optional field support_reports can add; missing %s' % missing)
if set(fields['guardianShadow']) != r.SHADOW_KEYS | r.SHADOW_OPTIONAL:
    sys.exit('The shadow sample must carry every key support_reports can add')
if [row['type'] for row in fields['powerSurvey']] != ['flt', 'other', 'ioft']:
    sys.exit('The survey sample must carry the type the helper sends for a name it cannot pass on')
print(json.dumps(out))
`;
function macPreviews(request) {
  const repo = fileURLToPath(new URL('..', import.meta.url));
  for (const python of ['/usr/bin/python3', 'python3']) {
    const run = spawnSync(python, ['-I', '-B', '-c', MAC_PREVIEW], {
      cwd: repo,
      input: JSON.stringify(request),
      encoding: 'utf8',
    });
    if (run.error) continue; // this Python isn't installed here
    assert.equal(run.status, 0, run.stderr);
    return JSON.parse(run.stdout);
  }
  return null;
}
test('a report the Mac app builds, every optional field on it, passes this check', (t) => {
  const request = {
    category: 'action',
    context: 'models',
    description: 'Turned the Manager on and it went back to Manual.',
    contact: 'tester',
    actionReason: 'timeout',
  };
  const previews = macPreviews(request);
  if (!previews) return t.skip('no python3 to build the Mac app report');
  const { actionReason: reason, ...rest } = request;
  const asked = { ...rest, reason };
  assert.equal(validSupportPreview(previews.full, asked), true, 'Mac, every optional field');
  assert.equal(validSupportPreview(previews.phone, asked), true, 'phone');
  assert.equal(validSupportPreview(previews.plain, rest), true, 'no optional field');
});
// The diagnostics export's timeline (native/bloom_events.py), checked here before the report is
// shown, saved or shared. It belongs to that export only: the report sent to the site never has it.
const entry = (event, fields, ageSeconds = 9) => ({
  event,
  ageSeconds,
  fields,
});
const timelineSample = () => [
  entry('mode.change', { from: 'off', to: 'on', why: 'user-on' }, 4),
  entry('pick.received', {
    model: 'model-1-Qwen-9B',
    from: 'mac',
    confirm: 'yes',
    req: '83df8202',
  }),
  entry('pick.done', {
    model: 'model-1-Qwen-9B',
    req: '83df8202',
    status: 'ok',
    why: 'done',
  }),
  entry('op.step', { step: 'wait-idle', status: 'start' }),
  entry('op.wait', {
    step: 'wait-idle',
    waited: 60,
    running: 1,
    waiting: 0,
    admission: 'open',
  }),
  entry('op.blocked', { code: 'busy', why: 'request-running', action: 'wait' }),
  entry('op.timeout', {
    step: 'wait-idle',
    waited: 900,
    code: 'drain-timeout',
  }),
  entry('darkbloom.cmd', {
    kind: 'restart-force',
    model: 'model-2-Gemma-12B',
    why: 'drain-timeout',
    result: 'ok',
    seconds: 4,
  }),
  entry('service.state', {
    loaded: 'yes',
    disabled: 'no',
    admission: 'open',
    model: 'model-3-Other-8B',
  }),
  entry('request.watch', {
    model: 'model-1-Qwen-9B',
    running: 1,
    waiting: 0,
    oldest: 840,
    gpu: 96,
    finished: 0,
    admission: 'open',
  }),
  entry('shadow.move', {
    from: 'model-1-Qwen-9B',
    to: 'model-2-Gemma-12B',
    why: 'pay-gain',
    gain: 12,
    cost: 3,
    how: 'live',
    conf: 'mid',
    old: 'hold',
  }),
  entry('shadow.home', {
    model: 'model-2-Gemma-12B',
    conf: 'high',
    agree: 'no',
    moves: 2,
  }),
  entry('mode.change', {}, 315576000),
];
test('the Mac app leaves the diagnostics timeline out of the report it sends', (t) => {
  const previews = macPreviews({
    category: 'action',
    context: 'models',
    description: 'Turned the Manager on and it went back to Manual.',
    contact: 'tester',
    actionReason: 'timeout',
  });
  if (!previews) return t.skip('no python3 to build the Mac app report');
  for (const [name, sent] of Object.entries(previews)) {
    const text = JSON.stringify(sent);
    assert.equal(text.includes('timeline'), false, name);
    assert.equal(text.includes('mode.change'), false, name);
  }
});
test('the report sent to the site rejects a timeline wherever it is put', async (t) => {
  for (const [name, path] of [
    ['envelope', ''],
    ['report', 'report'],
    ['diagnostics', 'report.diagnostics'],
  ]) {
    await t.test(name, () => {
      const value = preview();
      const target = path
        ? path.split('.').reduce((item, key) => item[key], value)
        : value;
      target.timeline = timelineSample();
      assert.equal(validSupportPreview(value, fields(), NOW), false);
    });
  }
});
test('the diagnostics timeline is optional: an older export, an empty list, or every event', () => {
  assert.equal(validTimeline({}), true);
  assert.equal(validTimeline({ timeline: [] }), true);
  assert.equal(validTimeline({ timeline: timelineSample() }), true);
  assert.deepEqual(Object.keys(timelineEvents), [
    'mode.change',
    'pick.received',
    'pick.done',
    'op.step',
    'op.wait',
    'op.blocked',
    'op.timeout',
    'darkbloom.cmd',
    'service.state',
    'request.watch',
    'shadow.move',
    'shadow.home',
    'nomodel.alert',
    'nomodel.clear',
    'recommend.change',
    'recommend.hour',
    'recommend.follow',
    'recommend.move',
    'recommend.release',
    'standard.veto',
    'manager.decide',
    'manager.weigh',
    'setup.step',
    'app.action',
    'alert.sent',
    'stall.step',
    'setting.change',
    'control.request',
    'agent.request',
    'levels.set',
    'estimate.input',
    'estimate.band',
    'estimate.shared',
    'flag.prompt',
    'flag.estgap',
    'advice.call',
    'advice.grade',
    'explore.start',
    'explore.end',
    'move.grade',
    'manager.choice',
    'manager.hold',
    'sense.shadow',
    'sense.model',
  ]);
  // Each event with every field it allows, as words and as numbers (a model field takes only its
  // alias); and with just one.
  for (const [event, names] of Object.entries(timelineEvents)) {
    const models = timelineModelFields[event] ?? [];
    for (const value of ['x', 7, 0]) {
      const set = (list) =>
        Object.fromEntries(
          list
            .filter((name) => !(models.includes(name) && value !== 'x'))
            .map((name) => [name, models.includes(name) ? 'model-1' : value]),
        );
      assert.equal(
        validTimeline({ timeline: [entry(event, set(names))] }),
        true,
        event,
      );
      assert.equal(
        validTimeline({ timeline: [entry(event, set([names[0]]))] }),
        true,
        event,
      );
    }
  }
});
test('the timeline takes a model only as its report alias, never its name', () => {
  const ok = (model) =>
    validTimeline({ timeline: [entry('pick.received', { model })] });
  // model-N, then the family and size the report already shows (native/diagnostics.py Models).
  for (const model of [
    'model-1',
    'model-12',
    'model-999',
    'model-1-Qwen',
    'model-1-Qwen-9B',
    'model-2-Gemma-12B',
    'model-3-GPT-OSS-20B',
    'model-4-Nemotron-3.5B',
    'model-5-Other',
    'model-6-Other-8B',
    'model-7-Qwen-0.5B',
    'model-8-Other-70.25B',
    'model-8-Other-70.2B',
  ])
    assert.equal(ok(model), true, model);
  for (const model of [
    // A real name or its repository path would name the model.
    'Qwen3.5-9B',
    'Gemma-3-12B',
    'Llama-3.1-8B-Instruct',
    'mlx-community/Qwen3.5-9B-4bit',
    'ab-'.repeat(21) + 'a',
    // Close to an alias but not one.
    'model',
    'model-',
    'model-0x1',
    'model-1000',
    'model--1',
    'Model-1',
    'model-1-qwen-9B',
    'model-1-Qwen-9b',
    'model-1-Qwen-9',
    'model-1-Qwen-B',
    'model-1-Qwen-9B-4bit',
    'model-1-Mistral-7B',
    'model-1-Other / combination',
    'model-1-Other-1.234B',
    'model-1-Qwen-9B ',
    'model-1/Qwen-9B',
    'model-1.local',
    'model-1-Qwen-9B.local',
    'mlx-community/model-1',
    'model-1\n',
  ])
    assert.equal(ok(model), false, JSON.stringify(model));
});
test('only the fields that name a model take a model alias, and take no number', () => {
  // The same value is a plain word anywhere else, so an alias or a name in the wrong place or a
  // number in a model field is refused.
  const ok = (event, fields) =>
    validTimeline({ timeline: [entry(event, fields)] });
  assert.equal(ok('shadow.move', { from: 'model-1', to: 'model-2-Gemma-12B' }), true);
  assert.equal(ok('shadow.move', { from: 'Qwen3.5-9B' }), false);
  assert.equal(ok('shadow.move', { to: 'mlx-community/Qwen3.5-9B-4bit' }), false);
  assert.equal(ok('shadow.move', { from: 7 }), false);
  assert.equal(ok('shadow.home', { model: 'model-1-Qwen-9B' }), true);
  assert.equal(ok('shadow.home', { model: 'Qwen3.5-9B' }), false);
  assert.equal(ok('shadow.home', { model: 0 }), false);
  // In mode.change from and to are modes, which are words.
  assert.equal(ok('mode.change', { from: 'off', to: 'on' }), true);
  assert.equal(ok('mode.change', { from: 'model-1' }), true);
  for (const [event, names] of Object.entries(timelineModelFields)) {
    assert.ok(timelineEvents[event], event);
    for (const name of names) {
      assert.ok(timelineEvents[event].includes(name), `${event} ${name}`);
      assert.equal(ok(event, { [name]: 'Qwen3.5-9B' }), false, `${event} ${name}`);
      assert.equal(ok(event, { [name]: 'model-1' }), true, `${event} ${name}`);
      assert.equal(ok(event, { [name]: 3 }), false, `${event} ${name}`);
    }
  }
});
test('rejects a timeline value that is an address, path, account, key, sentence or too long', () => {
  const hostile = [
    'https://example.com/x',
    'file:///Users/person',
    'a://b',
    'my-mac.tail1234.ts.net',
    'MY-MAC.TAIL1234.TS.NET',
    'x.Ts.Net',
    'ts.net',
    'person@example.com',
    '@person',
    '/Users/person',
    'Users/person/Library',
    '../escape',
    './here',
    'org/..',
    '..',
    '.hidden',
    '-flag',
    '_private',
    '~/Library',
    'C:\\Users\\person',
    '\\\\server\\share',
    'two words',
    'tab\there',
    'line\nbreak',
    'return\rhere',
    ' leading',
    'trailing ',
    '\u00a0',
    '\u200b',
    '\u0001',
    'a\u007fb',
    'a\u2215b',
    'a\uff20b',
    'caf\u00e9',
    'ab-'.repeat(22),
    '0123456789abcdef0123456789abcdef',
    'ABCDEFGHIJKLMNOPQRST',
    'token=abc',
    '<b>',
    '',
  ];
  // A word field, the model field (which takes a slash) and an enumerated one.
  for (const [event, name] of [
    ['mode.change', 'why'],
    ['pick.received', 'model'],
    ['pick.received', 'req'],
    ['request.watch', 'admission'],
  ])
    for (const value of hostile)
      assert.equal(
        validTimeline({ timeline: [entry(event, { [name]: value })] }),
        false,
        `${event} ${name} ${JSON.stringify(value)}`,
      );
  // A slash is the model's alone.
  for (const value of ['org/name', 'a/b'])
    assert.equal(
      validTimeline({ timeline: [entry('mode.change', { why: value })] }),
      false,
      value,
    );
});
test('rejects a timeline number that is negative, not finite, too large or not a number', () => {
  const ok = (value) =>
    validTimeline({ timeline: [entry('op.wait', { waited: value })] });
  for (const value of [0, 1, 840, 12.5, 1e9])
    assert.equal(ok(value), true, String(value));
  for (const value of [
    -1,
    NaN,
    Infinity,
    -Infinity,
    1e9 + 1,
    true,
    false,
    null,
    undefined,
    [],
    {},
    [1],
  ])
    assert.equal(ok(value), false, String(value));
});
test('rejects an unknown event, an unknown field, or a field that belongs to another event', () => {
  const bad = (item) => validTimeline({ timeline: [item] });
  for (const event of [
    'mode.changed',
    'Mode.Change',
    'mode.change ',
    'mode',
    '',
    'constructor',
    '__proto__',
    'toString',
    'hasOwnProperty',
    'https://example.com',
    7,
    null,
    undefined,
    ['mode.change'],
  ])
    assert.equal(bad(entry(event, {})), false, String(event));
  for (const name of [
    'account',
    'path',
    'prompt',
    'earnings',
    'https://example.com',
    'Model',
    '',
    'constructor',
    'gpu',
    'req',
  ])
    assert.equal(bad(entry('mode.change', { [name]: 'x' })), false, name);
  // A field this event does not have is rejected even where another event allows it.
  assert.equal(bad(entry('op.step', { waited: 3 })), false);
  assert.equal(bad(entry('pick.done', { confirm: 'yes' })), false);
  assert.equal(
    bad(entry('mode.change', JSON.parse('{"__proto__": "x"}'))),
    false,
  );
});
test('rejects a timeline entry that is not exactly an event, its age and its fields', () => {
  const bad = (item) => validTimeline({ timeline: [item] });
  const fine = () => entry('mode.change', { why: 'user-off' });
  assert.equal(bad(fine()), true);
  for (const item of [null, undefined, 'mode.change', 7, [], [fine()], {}])
    assert.equal(bad(item), false, JSON.stringify(item));
  for (const key of ['event', 'ageSeconds', 'fields']) {
    const missing = fine();
    delete missing[key];
    assert.equal(bad(missing), false, 'missing ' + key);
  }
  // No clock time, address or note beside the three keys.
  for (const extra of [
    ['at', '2026-10-25T00:47:51-0500'],
    ['text', 'mode.change from=on'],
    ['line', 'https://example.com'],
  ])
    assert.equal(bad({ ...fine(), [extra[0]]: extra[1] }), false, extra[0]);
  for (const fields of [
    null,
    undefined,
    'why=user-off',
    7,
    [],
    [['why', 'user-off']],
    true,
  ])
    assert.equal(bad({ ...fine(), fields }), false, JSON.stringify(fields));
  for (const ageSeconds of [0, 12.5, 315576000])
    assert.equal(bad({ ...fine(), ageSeconds }), true, String(ageSeconds));
  for (const ageSeconds of [
    -1,
    NaN,
    Infinity,
    315576001,
    '5',
    null,
    undefined,
    [5],
    {},
  ])
    assert.equal(bad({ ...fine(), ageSeconds }), false, String(ageSeconds));
});
test('caps the timeline at 200 events and takes only a list', () => {
  const list = (count) =>
    Array.from({ length: count }, (_, i) =>
      entry('op.step', { step: 'wait-idle', status: 'start' }, i),
    );
  assert.equal(validTimeline({ timeline: list(200) }), true);
  assert.equal(validTimeline({ timeline: list(201) }), false);
  assert.equal(validTimeline({ timeline: list(5000) }), false);
  for (const timeline of [
    null,
    undefined,
    {},
    'mode.change',
    0,
    true,
    { length: 0 },
    { 0: entry('op.step', {}), length: 1 },
  ])
    assert.equal(validTimeline({ timeline }), false, JSON.stringify(timeline));
  // A hostile entry in a long list still fails the whole list.
  const mixed = list(150);
  mixed[149] = entry('mode.change', { why: 'https://example.com' });
  assert.equal(validTimeline({ timeline: mixed }), false);
});
test('the timeline line counts the events in plain words', () => {
  assert.equal(timelineLine(undefined), 'None yet');
  assert.equal(timelineLine([]), 'None yet');
  assert.equal(timelineLine(timelineSample().slice(0, 1)), '1 event');
  assert.equal(timelineLine(timelineSample().slice(0, 2)), '2 events');
  assert.equal(
    timelineLine(Array(143).fill(timelineSample()[0])),
    '143 events',
  );
});
test('a bad timeline is dropped from the report and nothing else is', () => {
  const rest = () => ({
    schema: 'bloom-diagnostics-v1',
    app: { version: '1.64.1' },
    optimizer: { mode: 'on', recentDecisions: [], recentEvents: [] },
    issues: [],
  });
  // A good timeline, or none at all, leaves the report as it was: the very same object.
  for (const timeline of [timelineSample(), [], undefined]) {
    const report = timeline === undefined ? rest() : { ...rest(), timeline };
    const checked = hideBadTimeline(report);
    assert.equal(checked.hidden, false);
    assert.equal(checked.report, report);
  }
  // A bad one is cut out: the report keeps everything else, says it hid something, and the
  // original object is not changed.
  for (const timeline of [
    [entry('mode.change', { why: 'https://example.com' })],
    [entry('pick.received', { model: 'Qwen3.5-9B' })],
    [{ ...entry('op.step', {}), extra: 1 }],
    Array.from({ length: 201 }, () => entry('op.step', {})),
    'mode.change',
    null,
    {},
  ]) {
    const report = { ...rest(), timeline };
    const before = JSON.stringify(report);
    const checked = hideBadTimeline(report);
    assert.equal(checked.hidden, true, JSON.stringify(timeline));
    assert.deepEqual(checked.report, rest());
    assert.equal('timeline' in checked.report, false);
    assert.notEqual(checked.report, report);
    assert.equal(JSON.stringify(report), before);
    // Whatever is left is a report that passes.
    assert.equal(validTimeline(checked.report), true);
  }
});
test('rejects private or unexpected properties throughout the response envelope', async (t) => {
  for (const [name, path] of [
    ['envelope', ''],
    ['report', 'report'],
    ['diagnostics', 'report.diagnostics'],
    ['source', 'report.diagnostics.sources.0'],
  ]) {
    await t.test(name, () => {
      const value = preview();
      const target = path
        ? path.split('.').reduce((item, key) => item[key], value)
        : value;
      target.rawError =
        'account=private; /Users/person; https://private.example/token';
      assert.equal(validSupportPreview(value, fields(), NOW), false);
    });
  }
  const fullExport = {
    schema: 'bloom-diagnostics-v1',
    privacy: { earningsIncluded: false },
    optimizer: { recentDecisions: [] },
  };
  assert.equal(
    validSupportPreview(
      { report: fullExport, reviewToken: 'ab'.repeat(32) },
      fields(),
      NOW,
    ),
    false,
  );
});

test('requires every field and a strict object envelope', async (t) => {
  for (const invalid of [null, undefined, [], {}, 'report', false])
    assert.equal(validSupportPreview(invalid, fields(), NOW), false);
  for (const path of [
    'reviewToken',
    'report.schema',
    'report.id',
    'report.generatedAt',
    'report.appVersion',
    'report.surface',
    'report.category',
    'report.context',
    'report.description',
    'report.contact',
    'report.diagnostics',
    'report.diagnostics.available',
    'report.diagnostics.providerOnline',
    'report.diagnostics.sources.0.error',
  ]) {
    await t.test('missing ' + path, () => {
      const value = preview();
      const keys = path.split('.');
      let target = value;
      for (const key of keys.slice(0, -1)) target = target[key];
      delete target[keys.at(-1)];
      assert.equal(validSupportPreview(value, fields(), NOW), false);
    });
  }
});

test('rejects malformed values rather than coercing or exposing diagnostic free text', async (t) => {
  const cases = [
    ['reviewToken', 'A'.repeat(64)],
    ['reviewToken', 'a'.repeat(63)],
    ['reviewToken', 7],
    ['report.schema', '1'],
    ['report.id', 'A'.repeat(32)],
    ['report.id', 'a'.repeat(31)],
    ['report.id', null],
    ['report.category', 'crash'],
    ['report.context', '/Users/person/private'],
    ['report.surface', 'desktop'],
    ['report.appVersion', 'version 1'],
    ['report.appVersion', null],
    ['report.description', {}],
    ['report.contact', 42],
    ['report.diagnostics.available', 'true'],
    ['report.diagnostics.osMajor', -1],
    ['report.diagnostics.osMajor', 100],
    ['report.diagnostics.osMajor', 26.5],
    ['report.diagnostics.osMajor', '26'],
    ['report.diagnostics.osMajor', NaN],
    ['report.diagnostics.chipFamily', 'Apple M4 Max SN123'],
    ['report.diagnostics.chipFamily', 'M123'],
    ['report.diagnostics.memoryBand', '128 GB'],
    ['report.diagnostics.providerOnline', 'true'],
    ['report.diagnostics.providerVersion', 'private-build-path'],
    ['report.diagnostics.optimizerMode', 'my custom mode'],
    ['report.diagnostics.optimizerStatus', 'private error'],
    ['report.diagnostics.failureCode', 'private stack'],
    ['report.diagnostics.recoveryCode', 'private path'],
    ['report.diagnostics.sources', {}],
    ['report.diagnostics.sources', [null]],
    ['report.diagnostics.sources.0.name', 'account'],
    ['report.diagnostics.sources.0.status', 'private status'],
    ['report.diagnostics.sources.0.error', 'raw error'],
  ];
  for (const [index, [path, invalid]] of cases.entries())
    await t.test(index + ' ' + path, () => {
      const value = preview();
      setAt(value, path, invalid);
      assert.equal(validSupportPreview(value, fields(), NOW), false);
    });
  const value = preview();
  value.report.diagnostics.sources.push({
    ...value.report.diagnostics.sources[0],
  });
  assert.equal(validSupportPreview(value, fields(), NOW), false);
});

test('accepts only exactly reviewed user fields and never auto-fills contact', async (t) => {
  for (const key of ['category', 'context', 'description', 'contact'])
    await t.test(key, () => {
      const value = preview();
      value.report[key] = {
        category: 'ui',
        context: 'overview',
        description: 'Added by collector',
        contact: 'autofilled@example.com',
      }[key];
      assert.equal(validSupportPreview(value, fields(), NOW), false);
    });
  const input = {
    ...fields(),
    description: '  exact whitespace\n',
    contact: ' @person ',
  };
  assert.equal(validSupportPreview(preview(input), input, NOW), true);
});

test('rejects duplicate diagnostics source names even when each entry is valid', () => {
  const value = preview();
  value.report.diagnostics.sources = [
    { name: 'earnings', status: 'ok', error: 'none' },
    { name: 'earnings', status: 'stale', error: 'timeout' },
  ];
  assert.equal(validSupportPreview(value, fields(), NOW), false);
  value.report.diagnostics.sources[1].name = 'monitor';
  assert.equal(validSupportPreview(value, fields(), NOW), true);
});

test('enforces character limits by Unicode code point and the serialized UTF-8 limit', () => {
  const input = {
    ...fields(),
    description: '😀'.repeat(2000),
    contact: '😀'.repeat(254),
  };
  assert.equal(validSupportPreview(preview(input), input, NOW), true);
  for (const key of ['description', 'contact']) {
    const tooLong = { ...input, [key]: input[key] + '😀' };
    assert.equal(validSupportPreview(preview(tooLong), tooLong, NOW), false);
  }
  const escaped = {
    ...fields(),
    description: '\0'.repeat(2000),
    contact: '😀'.repeat(254),
  };
  const value = preview(escaped);
  assert.ok(Buffer.byteLength(JSON.stringify(value.report), 'utf8') > 12288);
  assert.equal(validSupportPreview(value, escaped, NOW), false);
});

test('timestamp window includes its boundaries and requires UTC ISO syntax', () => {
  for (const offset of [-DAY, 300000]) {
    const value = preview();
    value.report.generatedAt = new Date(NOW + offset).toISOString();
    assert.equal(validSupportPreview(value, fields(), NOW), true);
  }
  for (const invalid of [
    new Date(NOW - DAY - 1).toISOString(),
    new Date(NOW + 300001).toISOString(),
    '2026-09-20',
    '2026-09-20T07:00:00-05:00',
    'not a date',
    '2026-09-20T25:00:00Z',
  ]) {
    const value = preview();
    value.report.generatedAt = invalid;
    assert.equal(validSupportPreview(value, fields(), NOW), false);
  }
  for (const valid of [
    '2026-09-20T12:00:00Z',
    '2026-09-20T12:00:00.123456Z',
    '2026-09-20T12:00:00+00:00',
  ]) {
    const value = preview();
    value.report.generatedAt = valid;
    assert.equal(validSupportPreview(value, fields(), NOW), true);
  }
});

test('rejects impossible calendar dates even when Date.parse normalizes them', () => {
  const value = preview();
  value.report.generatedAt = '2026-02-30T12:00:00.000Z';
  assert.equal(
    validSupportPreview(value, fields(), Date.parse('2026-03-02T12:00:00Z')),
    false,
  );
});

test('only an exact matching sent receipt confirms submission', () => {
  const id = preview().report.id;
  assert.equal(validSupportReceipt({ status: 'sent', reportId: id }, id), true);
  for (const value of [
    null,
    {},
    [],
    { status: 'queued', reportId: id },
    { status: 'sent', reportId: 'f'.repeat(32) },
    { status: 'sent', reportId: id, details: 'raw server text' },
    { status: 'sent' },
    { reportId: id },
  ])
    assert.equal(validSupportReceipt(value, id), false);
});

test('supportRequest uses the fixed local route and exact reviewed send body', async (t) => {
  const body = {
    reportId: preview().report.id,
    reviewToken: preview().reviewToken,
    confirmed: true,
  };
  const calls = [];
  fakeFetch(t, async (url, options) => {
    calls.push({ url, options });
    return new Response(
      JSON.stringify({ status: 'sent', reportId: body.reportId }),
    );
  });
  assert.deepEqual(
    await supportRequest('send', body, new AbortController().signal, 100),
    { status: 'sent', reportId: body.reportId },
  );
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/support/send');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.cache, 'no-store');
  assert.deepEqual(calls[0].options.headers, {
    'Content-Type': 'application/json',
    'X-Bloom-Action': 'support',
  });
  assert.deepEqual(JSON.parse(calls[0].options.body), body);
  assert.equal(calls[0].options.signal.aborted, false);
});

test('supportRequest preview passes only supplied review fields to its local route', async (t) => {
  fakeFetch(t, async (url, options) => {
    assert.equal(url, '/api/support/preview');
    assert.deepEqual(JSON.parse(options.body), fields());
    return new Response(JSON.stringify(preview()));
  });
  assert.deepEqual(
    await supportRequest(
      'preview',
      fields(),
      new AbortController().signal,
      100,
    ),
    preview(),
  );
});

test('supportRequest parses non-OK JSON once and preserves only allowlisted error statuses', async (t) => {
  for (const status of [
    'busy',
    'expired',
    'rate_limited',
    'unavailable',
    'preview_limit',
  ])
    await t.test(status, async (st) => {
      let count = 0,
        reads = 0;
      const raw = 'SECRET_ACCOUNT /Users/private https://private.example/token';
      fakeFetch(st, async () => {
        count++;
        return {
          ok: false,
          text: async () => {
            reads++;
            return JSON.stringify({
              status,
              error: raw,
              message: raw,
              stack: raw,
              details: { token: raw },
            });
          },
        };
      });
      await assert.rejects(
        supportRequest('send', {}, new AbortController().signal, 100),
        (error) => {
          assert.ok(error instanceof SupportRequestError);
          assert.equal(error.status, status);
          assert.equal(error.message, 'unconfirmed');
          assert.equal(error.cause, undefined);
          assert.equal(error.details, undefined);
          assert.equal(JSON.stringify(error).includes(raw), false);
          assert.equal(String(error.stack).includes(raw), false);
          assert.deepEqual(Object.keys(error), ['status']);
          return true;
        },
      );
      assert.equal(count, 1);
      assert.equal(reads, 1);
    });
});

test('supportRequest treats unknown or malformed status values as unconfirmed', async (t) => {
  for (const [index, value] of [
    null,
    [],
    42,
    'busy',
    {},
    { status: 'sent' },
    { status: ' busy' },
    { status: 'PRIVATE_RAW_ERROR' },
    { status: 429 },
    { status: { message: 'private' } },
  ].entries())
    await t.test(String(index), async (st) => {
      fakeFetch(
        st,
        async () => new Response(JSON.stringify(value), { status: 503 }),
      );
      await assert.rejects(
        supportRequest('preview', {}, new AbortController().signal, 100),
        (error) => {
          assert.ok(error instanceof SupportRequestError);
          assert.equal(error.status, 'unconfirmed');
          assert.equal(error.message, 'unconfirmed');
          assert.equal(
            JSON.stringify(error).includes('PRIVATE_RAW_ERROR'),
            false,
          );
          return true;
        },
      );
    });
});

test('supportRequest bounds UTF-8 response size and rejects malformed JSON', async (t) => {
  fakeFetch(
    t,
    async () => new Response(JSON.stringify({ text: '😀'.repeat(5000) })),
  );
  await assert.rejects(
    supportRequest('preview', {}, new AbortController().signal, 100),
    /^Error: invalid$/,
  );
  t.mock.restoreAll();
  fakeFetch(t, async () => new Response('{not JSON'));
  await assert.rejects(
    supportRequest('preview', {}, new AbortController().signal, 100),
    SyntaxError,
  );
});

test('supportRequest times out stalled headers, aborts transport and never retries automatically', async (t) => {
  let count = 0,
    signal;
  fakeFetch(t, (_url, options) => {
    count++;
    signal = options.signal;
    return new Promise(() => {});
  });
  await assert.rejects(
    supportRequest('send', {}, new AbortController().signal, 15),
    /^Error: unconfirmed$/,
  );
  assert.equal(signal.aborted, true);
  assert.equal(count, 1);
});

test('supportRequest shares its deadline with a stalled response body', async (t) => {
  let signal,
    reads = 0;
  fakeFetch(t, async (_url, options) => {
    signal = options.signal;
    return {
      ok: true,
      text: () => {
        reads++;
        return new Promise(() => {});
      },
    };
  });
  await assert.rejects(
    supportRequest('preview', {}, new AbortController().signal, 15),
    /^Error: unconfirmed$/,
  );
  assert.equal(signal.aborted, true);
  assert.equal(reads, 1);
});

test('supportRequest forwards caller abort and removes its listener after completion', async (t) => {
  const caller = new AbortController();
  let signal;
  const removed = t.mock.method(caller.signal, 'removeEventListener');
  fakeFetch(t, (_url, options) => {
    signal = options.signal;
    return new Promise((resolve, reject) =>
      signal.addEventListener(
        'abort',
        () => reject(new DOMException('Cancelled', 'AbortError')),
        { once: true },
      ),
    );
  });
  const request = supportRequest('preview', {}, caller.signal, 500);
  caller.abort();
  await assert.rejects(request, { name: 'AbortError' });
  assert.equal(signal.aborted, true);
  assert.equal(removed.mock.calls.length, 1);
  assert.equal(removed.mock.calls[0].arguments[0], 'abort');
});

test('supportRequest begins aborted when the caller is already aborted', async (t) => {
  const caller = new AbortController();
  caller.abort();
  fakeFetch(t, async (_url, options) => {
    assert.equal(options.signal.aborted, true);
    throw new DOMException('Cancelled', 'AbortError');
  });
  await assert.rejects(supportRequest('preview', {}, caller.signal, 100), {
    name: 'AbortError',
  });
});

test('explicit retry after timeout retains the supplied ID and token with no hidden retry', async (t) => {
  const body = {
    reportId: preview().report.id,
    reviewToken: preview().reviewToken,
    confirmed: true,
  };
  const sent = [];
  fakeFetch(t, async (_url, options) => {
    sent.push(options.body);
    if (sent.length === 1) return new Promise(() => {});
    return new Response(
      JSON.stringify({ status: 'sent', reportId: body.reportId }),
    );
  });
  await assert.rejects(
    supportRequest('send', body, new AbortController().signal, 15),
    /^Error: unconfirmed$/,
  );
  assert.equal(sent.length, 1);
  await supportRequest('send', body, new AbortController().signal, 100);
  assert.equal(sent.length, 2);
  assert.equal(sent[0], sent[1]);
});

test('issue detection only changes local state, validates categories, and suppresses self-reporting', async (t) => {
  const { api, saved } = await store(t);
  let requests = 0;
  fakeFetch(t, async () => {
    requests++;
    throw Error('unexpected network');
  });
  for (const [category, area] of [
    ['manual', 'help'],
    ['raw-error', 'overview'],
    ['ui', 'https://private.example'],
  ])
    api.recordSupportIssue(category, area);
  assert.equal(api.getSupportIssues().prompt, null);
  assert.equal(saved.size, 0);
  api.setSupportReporting(true);
  api.recordSupportIssue('ui', 'overview');
  assert.equal(api.getSupportIssues().prompt, null);
  api.setSupportReporting(false);
  api.recordSupportIssue('ui', 'overview');
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'ui',
    context: 'overview',
  });
  assert.equal(requests, 0);
});

test('one prompt wins across multiple capture paths and only safe keys/timestamps persist', async (t) => {
  const { api, saved } = await store(t);
  let notifications = 0;
  const unsubscribe = api.subscribeSupportIssues(() => notifications++);
  api.recordSupportIssue('ui', 'overview');
  api.recordSupportIssue('ui', 'overview');
  api.recordSupportIssue('action', 'models');
  assert.equal(notifications, 1);
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'ui',
    context: 'overview',
  });
  assert.deepEqual(JSON.parse(saved.get(STORAGE)), {
    'ui:overview': NOW + 1800000,
  });
  unsubscribe();
  api.openSupportReport();
  assert.equal(notifications, 1);
});

test('automatic cooldown lasts thirty minutes without blocking manual reports', async (t) => {
  const { api, advance } = await store(t);
  api.recordSupportIssue('ui', 'overview');
  api.openSupportReport('ui', 'overview');
  assert.deepEqual(api.getSupportIssues().request, {
    category: 'ui',
    context: 'overview',
    sequence: 1,
  });
  advance(1800000 - 1);
  api.recordSupportIssue('ui', 'overview');
  assert.equal(api.getSupportIssues().prompt, null);
  api.openSupportReport('manual', 'help');
  assert.equal(api.getSupportIssues().request.sequence, 2);
  advance(1);
  api.recordSupportIssue('ui', 'overview');
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'ui',
    context: 'overview',
  });
});

test('dismissal snoozes a prompt for one day across store reloads', async (t) => {
  const { api, reload, advance } = await store(t);
  api.recordSupportIssue('connection', 'network');
  api.dismissSupportIssue();
  const fresh = await reload();
  fresh.recordSupportIssue('connection', 'network');
  assert.equal(fresh.getSupportIssues().prompt, null);
  advance(DAY - 1);
  fresh.recordSupportIssue('connection', 'network');
  assert.equal(fresh.getSupportIssues().prompt, null);
  advance(1);
  fresh.recordSupportIssue('connection', 'network');
  assert.deepEqual(fresh.getSupportIssues().prompt, {
    category: 'connection',
    context: 'network',
  });
});

test('a different prompt after reload preserves previous persisted snoozes', async (t) => {
  const { api, reload, saved } = await store(t);
  api.recordSupportIssue('ui', 'overview');
  api.dismissSupportIssue();
  const fresh = await reload();
  fresh.recordSupportIssue('connection', 'network');
  fresh.dismissSupportIssue();
  assert.equal(JSON.parse(saved.get(STORAGE))['ui:overview'], NOW + DAY);
  const again = await reload();
  again.recordSupportIssue('ui', 'overview');
  assert.equal(again.getSupportIssues().prompt, null);
});

test('persisting a prompt retains only allowlisted coarse keys and bounded numeric expiries', async (t) => {
  const stored = {
    'ui:overview': NOW + DAY,
    'private:raw': NOW + DAY,
    'connection:https://private.example': NOW + DAY,
    'model:models': 'raw stack',
    'setup:setup': NOW + DAY + 1,
    'action:models': NOW - 1,
  };
  const { api, saved } = await store(t, { [STORAGE]: JSON.stringify(stored) });
  api.recordSupportIssue('connection', 'network');
  const persisted = JSON.parse(saved.get(STORAGE));
  for (const [key, value] of Object.entries(persisted)) {
    const [category, context] = key.split(':');
    assert.ok(api.supportCategories.includes(category));
    assert.ok(api.supportContexts.includes(context));
    assert.equal(typeof value, 'number');
    assert.ok(value > NOW && value <= NOW + DAY);
  }
  assert.equal(JSON.stringify(persisted).includes('private'), false);
  assert.equal(JSON.stringify(persisted).includes('raw stack'), false);
});

test('malformed and implausibly distant stored preferences cannot suppress reporting forever', async (t) => {
  const { api, saved } = await store(t, { [STORAGE]: '{broken json' });
  api.recordSupportIssue('ui', 'overview');
  assert.equal(api.getSupportIssues().prompt.category, 'ui');
  api.openSupportReport();
  saved.set(
    STORAGE,
    JSON.stringify({
      'connection:network': NOW + DAY + 1,
      'model:models': 'private',
    }),
  );
  api.recordSupportIssue('connection', 'network');
  assert.equal(api.getSupportIssues().prompt.category, 'connection');
});

test('unavailable browser storage does not block local prompting or manual reports', async (t) => {
  const { api } = await store(t);
  t.mock.method(localStorage, 'getItem', () => {
    throw Error('storage blocked');
  });
  t.mock.method(localStorage, 'setItem', () => {
    throw Error('storage blocked');
  });
  api.recordSupportIssue('ui', 'overview');
  assert.equal(api.getSupportIssues().prompt.category, 'ui');
  api.dismissSupportIssue();
  api.openSupportReport();
  assert.equal(api.getSupportIssues().request.category, 'manual');
});

test('connection conditions require at least sixty seconds of continuous failure', async (t) => {
  const { api, advance } = await store(t);
  api.observeSupportCondition('connection', 'earnings', true);
  advance(59999);
  api.observeSupportCondition('connection', 'earnings', true);
  assert.equal(api.getSupportIssues().prompt, null);
  advance(1);
  api.observeSupportCondition('connection', 'earnings', true);
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'connection',
    context: 'earnings',
  });
});

test('a success resets the continuous-failure timer and conditions remain independent', async (t) => {
  const { api, advance } = await store(t);
  api.observeSupportCondition('connection', 'earnings', true);
  advance(40000);
  api.observeSupportCondition('connection', 'earnings', false);
  api.observeSupportCondition('connection', 'network', true);
  advance(20000);
  api.observeSupportCondition('connection', 'earnings', true);
  assert.equal(api.getSupportIssues().prompt, null);
  advance(39999);
  api.observeSupportCondition('connection', 'earnings', true);
  api.observeSupportCondition('connection', 'network', true);
  assert.equal(api.getSupportIssues().prompt, null);
  advance(1);
  api.observeSupportCondition('connection', 'network', true);
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'connection',
    context: 'network',
  });
});

test('only fresh failed model results prompt; raw result details are discarded', async (t) => {
  const { api, advance, saved } = await store(t);
  for (const value of [
    null,
    {},
    { at: '123', outcome: 'failed' },
    { at: Infinity, outcome: 'failed' },
    { at: NOW / 1000 - 1, outcome: 'failed' },
    { at: NOW / 1000 + 301, outcome: 'failed' },
    { at: NOW / 1000, outcome: 'switched' },
    { at: NOW / 1000, outcome: 'deferred' },
    { at: NOW / 1000, outcome: 'private-error' },
    // A verified restore: the manager's routine self-heal, or a failed switch whose
    // previous model came back (native/manager.py restored(), optimizer.py switch()).
    { at: NOW / 1000, outcome: 'recovered' },
  ])
    api.observeModelResult(value);
  assert.equal(api.getSupportIssues().prompt, null);
  advance(1000);
  api.observeModelResult({
    at: NOW / 1000 + 1,
    outcome: 'failed',
    error: 'secret stack and account',
    model: 'private model',
    path: '/Users/private',
  });
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'model',
    context: 'models',
  });
  assert.equal(JSON.stringify([...saved]).includes('secret'), false);
  assert.equal(
    JSON.stringify(api.getSupportIssues()).includes('private'),
    false,
  );
});

test('same model result stays deduplicated after cooldown while a fresh failure can prompt', async (t) => {
  const { api, advance } = await store(t);
  const result = { at: NOW / 1000, outcome: 'failed' };
  api.observeModelResult(result);
  api.openSupportReport('model', 'models');
  advance(1800000);
  api.observeModelResult(result);
  assert.equal(api.getSupportIssues().prompt, null);
  // Routine self-heals every few minutes never prompt.
  for (let i = 1; i <= 3; i++) {
    advance(60000);
    api.observeModelResult({ at: Date.now() / 1000, outcome: 'recovered' });
  }
  assert.equal(api.getSupportIssues().prompt, null);
  api.observeModelResult({ at: Date.now() / 1000, outcome: 'failed' });
  assert.equal(api.getSupportIssues().prompt.category, 'model');
});

test('validation issues are their own category, name an allowlisted validator and send without it', async (t) => {
  const { api } = await store(t);
  api.recordSupportIssue('validation', 'models', 'run-status');
  const prompt = api.getSupportIssues().prompt;
  // The run status is read on the overview; the context carries which validator failed.
  assert.deepEqual(prompt, {
    category: 'validation',
    context: 'overview',
    source: 'run-status',
  });
  assert.equal(api.supportIssueTitle(prompt), 'Couldn’t read the run status');
  assert.equal(
    api.supportIssueTitle({ category: 'connection', context: 'models' }),
    'A connection needs attention',
  );
  // A connection problem in the same area is a different issue with its own mute.
  api.dismissSupportIssue();
  api.recordSupportIssue('connection', 'models');
  assert.equal(api.getSupportIssues().prompt.category, 'connection');
  api.dismissSupportIssue();
  // Unknown names (never raw error text) are left out; other categories carry none.
  api.recordSupportIssue(
    'validation',
    'hardware',
    'TypeError: secret at /Users/x',
  );
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'validation',
    context: 'hardware',
  });
  api.dismissSupportIssue();
  api.recordSupportIssue('ui', 'network', 'optimizer');
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'ui',
    context: 'network',
  });
  // A dropped section counts once it persists for a minute.
  api.dismissSupportIssue();
  api.observeSupportCondition('validation', 'setup', true, NOW, 'optimizer');
  assert.equal(api.getSupportIssues().prompt, null);
  api.observeSupportCondition(
    'validation',
    'setup',
    true,
    NOW + 60000,
    'optimizer',
  );
  assert.equal(api.getSupportIssues().prompt.source, 'optimizer');
});

test('a quick report sends only the report fields, not the validator name', async (t) => {
  t.mock.method(Date, 'now', () => NOW);
  const bodies = [];
  fakeFetch(t, async (url, options) => {
    const body = JSON.parse(options.body);
    bodies.push(body);
    if (String(url).endsWith('/preview'))
      return new Response(
        JSON.stringify(
          preview({
            category: 'validation',
            context: 'models',
            description: '',
            contact: '',
          }),
        ),
      );
    return new Response(
      JSON.stringify({ status: 'sent', reportId: preview().report.id }),
    );
  });
  await quickSupportReport(
    {
      category: 'validation',
      context: 'models',
      source: 'run-status',
      description: '',
      contact: '',
    },
    new AbortController().signal,
    true,
  );
  assert.deepEqual(bodies[0], {
    category: 'validation',
    context: 'models',
    description: '',
    contact: '',
    automatic: true,
  });
});

test('report categories match the Mac app backend', async () => {
  const python = await source('../native/support_reports.py');
  const line = python.match(/^CATEGORIES = \{([^}]*)\}/m)[1];
  const backend = [...line.matchAll(/'([a-z]+)'/g)].map((m) => m[1]).sort();
  const { supportCategories } = await import(
    moduleUrl(compile(await source('support-issues.ts')))
  );
  assert.deepEqual([...supportCategories].sort(), backend);
});

test('unknown navigation context stays coarse and SSR state remains empty', async (t) => {
  const { api } = await store(t);
  for (const [input, expected] of [
    ['credits', 'earnings'],
    ['optimizer-tools', 'models'],
    ['processes', 'hardware'],
    ['fleet', 'network'],
    ['access', 'phone'],
    ['support', 'help'],
    ['setup', 'setup'],
    ['https://private.example/path?secret=yes', 'unknown'],
  ])
    assert.equal(api.supportContext(input), expected);
  api.setSupportContext('https://private.example/path?secret=yes');
  api.recordSupportIssue('ui');
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'ui',
    context: 'unknown',
  });
  assert.deepEqual(api.getServerSupportIssues(), {
    prompt: null,
    request: null,
  });
});

test('one-tap report previews then sends the exact frozen report and returns its ID', async (t) => {
  t.mock.method(Date, 'now', () => NOW);
  const input = {
    category: 'model',
    context: 'models',
    description: 'switch failed',
    contact: '',
  };
  const calls = [];
  fakeFetch(t, async (url, options) => {
    calls.push([
      url,
      JSON.parse(options.body),
      options.headers['X-Bloom-Action'],
    ]);
    const body = url.endsWith('/preview')
      ? { report: preview(input).report, reviewToken: 'a'.repeat(64) }
      : { status: 'sent', reportId: preview(input).report.id };
    return new Response(JSON.stringify(body), { status: 200 });
  });
  assert.equal(
    await quickSupportReport(input, new AbortController().signal),
    preview(input).report.id,
  );
  assert.deepEqual(
    calls.map((c) => c[0]),
    ['/api/support/preview', '/api/support/send'],
  );
  assert.deepEqual(calls[0][1], input);
  assert.deepEqual(calls[1][1], {
    reportId: preview(input).report.id,
    reviewToken: 'a'.repeat(64),
    confirmed: true,
  });
  assert.ok(calls.every((c) => c[2] === 'support'));
});
test('automatic reports tell the Mac app so it can apply its shared limit', async (t) => {
  t.mock.method(Date, 'now', () => NOW);
  const input = {
    category: 'model',
    context: 'models',
    description: '',
    contact: '',
  };
  const bodies = [];
  fakeFetch(t, async (url, options) => {
    bodies.push(JSON.parse(options.body));
    const body = url.endsWith('/preview')
      ? { report: preview(input).report, reviewToken: 'a'.repeat(64) }
      : { status: 'sent', reportId: preview(input).report.id };
    return new Response(JSON.stringify(body), { status: 200 });
  });
  await quickSupportReport(input, new AbortController().signal, true);
  assert.deepEqual(bodies[0], { ...input, automatic: true });
  assert.equal(bodies.length, 2);
});
test('one-tap report never sends when the preview does not match the tapped issue', async (t) => {
  t.mock.method(Date, 'now', () => NOW);
  const sent = [];
  fakeFetch(t, async (url) => {
    sent.push(url);
    return new Response(
      JSON.stringify({ report: preview().report, reviewToken: 'a'.repeat(64) }),
      { status: 200 },
    );
  });
  await assert.rejects(
    quickSupportReport(
      { category: 'model', context: 'models', description: '', contact: '' },
      new AbortController().signal,
    ),
    SupportRequestError,
  );
  assert.deepEqual(sent, ['/api/support/preview']);
});
test('auto-send setting reads only an explicit true and writes through the support route', async (t) => {
  const bodies = [];
  fakeFetch(t, async (url, options) => {
    if (!options?.method)
      return new Response(
        JSON.stringify(url.endsWith('/auto') ? { autoSend: 'true' } : {}),
        { status: 200 },
      );
    bodies.push(JSON.parse(options.body));
    return new Response(JSON.stringify({ autoSend: true }), { status: 200 });
  });
  assert.equal(await readAutoSend(new AbortController().signal), false);
  assert.equal(await writeAutoSend(true, new AbortController().signal), true);
  assert.deepEqual(bodies, [{ autoSend: true }]);
});

test('an automatic report clears only the prompt it sent', async (t) => {
  const { api, saved } = await store(t);
  api.recordSupportIssue('connection', 'models');
  const sent = api.getSupportIssues().prompt;
  api.clearSupportPrompt();
  api.recordSupportIssue('model', 'models');
  api.clearAutoSentPrompt(sent);
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'model',
    context: 'models',
  });
  assert.equal(
    JSON.parse(saved.get(STORAGE))['connection:models'],
    NOW + 6 * 3600000,
  );
});
test('an automatic report mutes the same problem for six hours', async (t) => {
  const { api, saved } = await store(t);
  api.recordSupportIssue('connection', 'models');
  api.clearAutoSentPrompt();
  assert.equal(api.getSupportIssues().prompt, null);
  assert.equal(
    JSON.parse(saved.get(STORAGE))['connection:models'],
    NOW + 6 * 3600000,
  );
  api.recordSupportIssue('connection', 'models');
  assert.equal(api.getSupportIssues().prompt, null);
});

test('a refused or failed automatic send clears its prompt so later problems still prompt', async (t) => {
  const { api, saved, advance } = await store(t);
  api.recordSupportIssue('validation', 'models', 'optimizer');
  const issue = api.getSupportIssues().prompt;
  // The Mac app holds it back: the same problem was reported within 24 hours.
  const sent = await api.autoSendSupportPrompt(issue, async () => {
    throw new SupportRequestError('rate_limited');
  });
  assert.equal(sent, false);
  assert.equal(api.getSupportIssues().prompt, null);
  // Not retried in a loop: the refused problem waits six hours.
  assert.equal(
    JSON.parse(saved.get(STORAGE))['validation:models'],
    NOW + 6 * 3600000,
  );
  api.recordSupportIssue('validation', 'models', 'optimizer');
  assert.equal(api.getSupportIssues().prompt, null);
  // Later problems of another kind are not dropped.
  api.observeModelResult({ at: NOW / 1000 + 1, outcome: 'failed' });
  const next = api.getSupportIssues().prompt;
  assert.deepEqual(next, { category: 'model', context: 'models' });
  let calls = 0;
  assert.equal(
    await api.autoSendSupportPrompt(next, async () => {
      calls++;
    }),
    true,
  );
  assert.equal(calls, 1);
  assert.equal(api.getSupportIssues().prompt, null);
  advance(1000);
  api.recordSupportIssue('connection', 'network');
  assert.equal(api.getSupportIssues().prompt.category, 'connection');
});

test('a switch that failed and was rolled back still prompts; a routine restore does not', async (t) => {
  const { api, advance } = await store(t);
  const at = NOW / 1000 + 1;
  const runs = [
    { id: 2, at: at - 60, completedAt: at, result: 'recovered' },
    { id: 1, at: at - 900, completedAt: at - 800, result: 'switched' },
  ];
  // The manager's own restore: no switch run ended with it.
  api.observeModelResult({ at: at - 800, outcome: 'recovered' }, runs);
  api.observeModelResult({ at: at + 5, outcome: 'recovered' }, runs);
  assert.equal(api.getSupportIssues().prompt, null);
  // Seen first without the switch history (the run view), then with it.
  api.observeModelResult({ at, outcome: 'recovered' });
  assert.equal(api.getSupportIssues().prompt, null);
  api.observeModelResult({ at, outcome: 'recovered' }, runs);
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'model',
    context: 'models',
  });
  api.dismissSupportIssue();
  // A result that names its failure stage or code counts too.
  const other = await store(t);
  advance(0);
  other.api.observeModelResult({
    at,
    outcome: 'recovered',
    stage: 'verify',
    code: 'readiness-timeout',
  });
  assert.equal(other.api.getSupportIssues().prompt.category, 'model');
});

test('validation reports name the failing validator through the report context', async (t) => {
  const contexts = {};
  for (const source of Object.keys((await store(t)).api.validationSources)) {
    const { api } = await store(t);
    api.recordSupportIssue('validation', 'unknown', source);
    const prompt = api.getSupportIssues().prompt;
    assert.equal(prompt.source, source);
    assert.ok(api.supportContexts.includes(prompt.context));
    contexts[source] = prompt.context;
  }
  assert.deepEqual(contexts, {
    'run-status': 'overview',
    optimizer: 'models',
    'optimizer-controls': 'setup',
    'model-controls': 'models',
    reputation: 'network',
  });
});

// "action · models" reports (Oct 1 digest: five from 1.36.63, no note): a refusal the Mac app
// explains on screen is not a problem report; no reply, a 5xx or an unusable reply still is.
const named = (name, message = 'x') =>
  Object.assign(new Error(message), { name });
test('a failed model or optimizer request: expected refusals are told apart from real failures', async (t) => {
  const { api } = await store(t);
  const said = (error) => ({ error });
  for (const [label, error, reply, expected] of [
    [
      'busy (409)',
      Error('wait'),
      {
        status: 409,
        body: { error: 'The Manager is switching to X.', code: 'busy' },
      },
      { reason: 'busy', expected: true },
    ],
    [
      'Darkbloom offline (400)',
      Error('w'),
      {
        status: 400,
        body: said(
          'Waiting for fresh readings for the current provider session.',
        ),
      },
      { reason: 'refused', expected: true },
    ],
    [
      'Darkbloom stopped (400)',
      Error('w'),
      { status: 400, body: said('Start Darkbloom on this Mac first.') },
      { reason: 'refused', expected: true },
    ],
    [
      'Manager strategy (400)',
      Error('w'),
      {
        status: 400,
        body: said(
          'Seven-day tests and historical optimization need the legacy strategy.',
        ),
      },
      { reason: 'refused', expected: true },
    ],
    [
      'status changed (400)',
      Error('w'),
      {
        status: 400,
        body: said(
          'The control status changed. Refresh it before trying again.',
        ),
      },
      { reason: 'refused', expected: true },
    ],
    [
      'no session (403)',
      Error('w'),
      {
        status: 403,
        body: {
          status: 'session',
          error: 'Open BloomGauge on this Mac to change settings.',
        },
      },
      { reason: 'refused', expected: true },
    ],
    [
      '403 page without words',
      named('SyntaxError'),
      { status: 403 },
      { reason: 'refused', expected: false },
    ],
    [
      '400 with an empty error',
      Error('w'),
      { status: 400, body: said('  ') },
      { reason: 'refused', expected: false },
    ],
    [
      '409 not busy, no words',
      Error('w'),
      { status: 409, body: {} },
      { reason: 'refused', expected: false },
    ],
    [
      '5xx in words',
      Error('w'),
      { status: 503, body: said('Could not confirm the switch request.') },
      { reason: 'server-error', expected: false },
    ],
    [
      '5xx page',
      named('SyntaxError'),
      { status: 502 },
      { reason: 'server-error', expected: false },
    ],
    [
      'timeout (AbortSignal.timeout)',
      named('TimeoutError'),
      undefined,
      { reason: 'timeout', expected: false },
    ],
    [
      'timeout (abort after 15 s)',
      named('AbortError'),
      undefined,
      { reason: 'timeout', expected: false },
    ],
    [
      'timeout reading the body',
      named('TimeoutError'),
      { status: 200 },
      { reason: 'timeout', expected: false },
    ],
    [
      'no reply (fetch failed)',
      new TypeError('Failed to fetch'),
      undefined,
      { reason: 'server-error', expected: false },
    ],
    [
      'incomplete reply',
      Error('The reply was incomplete.'),
      { status: 200, body: {} },
      { reason: 'incomplete', expected: false },
    ],
    [
      'unreadable 200',
      named('SyntaxError'),
      { status: 200 },
      { reason: 'incomplete', expected: false },
    ],
    [
      'stale 200',
      Error('Waiting for fresh control status.'),
      { status: 200, body: { at: 1 } },
      { reason: 'incomplete', expected: false },
    ],
    [
      'page bug after a 200',
      new TypeError('x is undefined'),
      { status: 200, body: {} },
      { reason: 'unknown', expected: false },
    ],
    ['not an Error', 'boom', undefined, { reason: 'unknown', expected: false }],
    [
      'Autopilot’s own refusal (a Join the Mac explained in words)',
      named('Refused'),
      undefined,
      { reason: 'refused', expected: true },
    ],
    [
      'a redirect',
      Error('w'),
      { status: 302 },
      { reason: 'unknown', expected: false },
    ],
  ]) {
    const failure = api.actionFailure(error, reply);
    assert.deepEqual(failure, expected, label);
    assert.ok(api.actionReasons.includes(failure.reason), label);
  }
});

// Report 6e9aa78e (Oct 6, 1.36.71, phone · action · models, server-error, no note): on the
// phone, a dropped link to the Mac or Tailscale Serve's own 5xx page is said on screen, not
// reported. A 5xx in the Mac app's words is a real failure there, on either surface.
test('on the phone, a request that never reached the Mac is shown, not reported', async (t) => {
  const { api } = await store(t);
  const unreachable = {
    reason: 'offline',
    expected: true,
    message: api.macUnreachable,
  };
  const reported = (reason) => ({ reason, expected: false });
  const ours = {
    error:
      'Could not confirm the switch request. Check its live status before retrying.',
  };
  for (const [label, error, reply, phone, expected] of [
    [
      'phone: no reply',
      new TypeError('Load failed'),
      undefined,
      true,
      unreachable,
    ],
    [
      'phone: 502 page',
      named('SyntaxError'),
      { status: 502 },
      true,
      unreachable,
    ],
    [
      'phone: 503 page',
      named('SyntaxError'),
      { status: 503 },
      true,
      unreachable,
    ],
    [
      'phone: 504 page',
      named('SyntaxError'),
      { status: 504 },
      true,
      unreachable,
    ],
    [
      'phone: 502 without words',
      Error('w'),
      { status: 502, body: {} },
      true,
      unreachable,
    ],
    [
      'phone: 503 in the Mac app’s words',
      Error('w'),
      { status: 503, body: ours },
      true,
      reported('server-error'),
    ],
    [
      'phone: 500 page',
      named('SyntaxError'),
      { status: 500 },
      true,
      reported('server-error'),
    ],
    [
      'phone: timeout',
      named('TimeoutError'),
      undefined,
      true,
      reported('timeout'),
    ],
    ['phone: not an Error', 'boom', undefined, true, reported('unknown')],
    [
      'phone: busy',
      Error('w'),
      { status: 409, body: { error: 'Wait.', code: 'busy' } },
      true,
      { reason: 'busy', expected: true },
    ],
    [
      'Mac: no reply',
      new TypeError('Failed to fetch'),
      undefined,
      false,
      reported('server-error'),
    ],
    [
      'Mac: 502 page',
      named('SyntaxError'),
      { status: 502 },
      false,
      reported('server-error'),
    ],
    [
      'Mac: 503 in the Mac app’s words',
      Error('w'),
      { status: 503, body: ours },
      false,
      reported('server-error'),
    ],
  ]) {
    const failure = api.actionFailure(error, reply, phone);
    assert.deepEqual(failure, expected, label);
    assert.ok(api.actionReasons.includes(failure.reason), label);
  }
  assert.equal(api.recordActionFailure('models', unreachable), unreachable);
  assert.equal(api.getSupportIssues().prompt, null);
  assert.doesNotMatch(api.macUnreachable, /optimizer|terminal/i);
});

test('the phone page is the HTTPS one (Tailscale Serve), the Mac’s own is http on localhost', async (t) => {
  const { api } = await store(t);
  const original = Object.getOwnPropertyDescriptor(globalThis, 'location');
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'location', original);
    else delete globalThis.location;
  });
  for (const [href, phone] of [
    ['https://studio.tail1234.ts.net:8443/', true],
    ['http://127.0.0.1:8765/', false],
    ['http://localhost:5173/', false],
  ]) {
    Object.defineProperty(globalThis, 'location', {
      configurable: true,
      value: new URL(href),
    });
    assert.equal(api.onPhonePage(), phone, href);
    assert.equal(
      api.actionFailure(new TypeError('Load failed')).reason,
      phone ? 'offline' : 'server-error',
      href,
    );
  }
  delete globalThis.location;
  assert.equal(api.onPhonePage(), false, 'no page');
});

test('only an unexpected request failure prompts an action report', async (t) => {
  const { api } = await store(t);
  api.recordActionFailure('models', { reason: 'busy', expected: true });
  api.recordActionFailure('models', { reason: 'refused', expected: true });
  assert.equal(api.getSupportIssues().prompt, null);
  api.recordActionFailure('models', { reason: 'timeout', expected: false });
  assert.deepEqual(api.getSupportIssues().prompt, {
    category: 'action',
    context: 'models',
    reason: 'timeout',
  });
});

test('a reason stays with action issues only, and only from the site’s list', async (t) => {
  for (const [category, reason, expected] of [
    ['action', 'server-error', 'server-error'],
    ['action', 'bogus', undefined],
    ['action', undefined, undefined],
    ['ui', 'timeout', undefined],
    ['connection', 'timeout', undefined],
    ['model', 'incomplete', undefined],
  ]) {
    const { api } = await store(t);
    api.recordSupportIssue(category, 'models', undefined, reason);
    const prompt = api.getSupportIssues().prompt;
    assert.equal(prompt.category, category);
    assert.equal(prompt.reason, expected, `${category} ${reason}`);
    assert.equal(Object.hasOwn(prompt, 'reason'), expected !== undefined);
  }
});

const actionFields = (reason = 'timeout') => ({
  category: 'action',
  context: 'models',
  reason,
  description: '',
  contact: '',
});
function actionPreview(reason = 'timeout') {
  const value = preview({
    category: 'action',
    context: 'models',
    description: '',
    contact: '',
  });
  if (reason !== null) value.report.diagnostics.actionReason = reason;
  return value;
}
test('an action report carries exactly the reason its prompt had', () => {
  for (const reason of [
    'timeout',
    'offline',
    'busy',
    'refused',
    'incomplete',
    'server-error',
    'unknown',
  ])
    assert.equal(
      validSupportPreview(actionPreview(reason), actionFields(reason), NOW),
      true,
      reason,
    );
  // With the other optional fields too.
  const all = actionPreview('incomplete');
  all.report.diagnostics.optimizerStrategy = 'manager';
  all.report.diagnostics.guardianShadow = shadow();
  assert.equal(validSupportPreview(all, actionFields('incomplete'), NOW), true);
  // An action report from before the reason (or a prompt without one) has none.
  assert.equal(
    validSupportPreview(actionPreview(null), actionFields(null), NOW),
    true,
  );
  for (const [label, value, input] of [
    ['missing', actionPreview(null), actionFields('timeout')],
    ['not asked for', actionPreview('timeout'), actionFields(null)],
    ['different', actionPreview('busy'), actionFields('timeout')],
    ['not on the list', actionPreview('bogus'), actionFields('bogus')],
    ['empty', actionPreview(''), actionFields('')],
  ])
    assert.equal(validSupportPreview(value, input, NOW), false, label);
});

test('a report of any other category never carries an action reason', async (t) => {
  const { supportCategories } = await import(moduleUrl(issuesCode));
  for (const category of supportCategories.filter((c) => c !== 'action')) {
    const input = {
      category,
      context: 'models',
      description: '',
      contact: '',
    };
    // Even a prompt that somehow has a reason: none is asked for, and none is accepted.
    const value = preview(input);
    value.report.diagnostics.actionReason = 'timeout';
    assert.equal(
      validSupportPreview(value, { ...input, reason: 'timeout' }, NOW),
      false,
      category,
    );
    assert.equal(
      validSupportPreview(preview(input), { ...input, reason: 'timeout' }, NOW),
      true,
      category,
    );
    const bodies = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
      bodies.push(JSON.parse(options.body));
      return new Response(
        JSON.stringify(
          String(url).endsWith('/preview')
            ? preview(input)
            : { status: 'sent', reportId: preview().report.id },
        ),
      );
    });
    t.mock.method(Date, 'now', () => NOW);
    for (const automatic of [false, true])
      await quickSupportReport(
        { ...input, reason: 'timeout' },
        new AbortController().signal,
        automatic,
      );
    assert.ok(
      bodies.every((body) => !Object.hasOwn(body, 'actionReason')),
      category,
    );
    t.mock.restoreAll();
  }
});

test('a one-tap or automatic action report asks the Mac app for its reason', async (t) => {
  t.mock.method(Date, 'now', () => NOW);
  const bodies = [];
  fakeFetch(t, async (url, options) => {
    bodies.push(JSON.parse(options.body));
    return new Response(
      JSON.stringify(
        String(url).endsWith('/preview')
          ? actionPreview('server-error')
          : { status: 'sent', reportId: preview().report.id },
      ),
    );
  });
  const issue = {
    category: 'action',
    context: 'models',
    reason: 'server-error',
  };
  await quickSupportReport(
    { ...issue, description: '', contact: '' },
    new AbortController().signal,
    true,
  );
  assert.deepEqual(bodies[0], {
    category: 'action',
    context: 'models',
    description: '',
    contact: '',
    actionReason: 'server-error',
    automatic: true,
  });
  // A preview that lost the reason is not sent.
  bodies.length = 0;
  fakeFetch(t, async (url, options) => {
    bodies.push(JSON.parse(options.body));
    return new Response(JSON.stringify(actionPreview(null)));
  });
  await assert.rejects(
    quickSupportReport(
      { ...issue, description: '', contact: '' },
      new AbortController().signal,
    ),
    SupportRequestError,
  );
  assert.equal(bodies.length, 1);
});

test('the action reasons are the website’s list', async () => {
  const { actionReasons } = await import(moduleUrl(issuesCode));
  assert.deepEqual(
    [...actionReasons],
    [
      'timeout',
      'offline',
      'busy',
      'refused',
      'incomplete',
      'server-error',
      'unknown',
    ],
  );
});

test('every model and optimizer action reports through actionFailure, with the reply status', async () => {
  const sites = {
    'manual-model.tsx': [1, 'reply'],
    // Beta 59: Manager actions, On / Manual, and Control › Now's Confirm (mode-confirm).
    'optimizer-control.tsx': [3, 'reply'],
    // 1.62: optimizer-tab.tsx's one action was Choose models' Refresh models, gone with the view
    // (Control keeps its own Refresh).
  };
  for (const [file, [count, name]] of Object.entries(sites)) {
    const code = await source('../components/dashboard/' + file);
    assert.doesNotMatch(code, /recordSupportIssue\(\s*'action'/, file);
    const calls =
      code.match(
        /const failure = recordActionFailure\(\s*'models',\s*actionFailure\((?:e|error), (\w+)\),?\s*\)/g,
      ) ?? [];
    assert.equal(calls.length, count, file);
    assert.ok(
      calls.every((call) => call.includes(`, ${name})`)),
      file,
    );
    // Its words, when it has them (the phone couldn't reach the Mac), are the ones shown.
    assert.equal(
      code.match(/set(?:Action|Confirm)Error\(\s*failure\.message \?\?/g)?.length,
      count,
      file + ' shows the failure’s words',
    );
    // The status is kept before the body is read, so an unreadable reply still has one.
    const kept =
      code.match(
        new RegExp(
          `${name} = \\{ status: (?:response|res)\\.status \\};\\n\\s+const \\w+(?:: unknown)? = (?:\\()?await (?:response|res)\\.json\\(\\)`,
          'g',
        ),
      ) ?? [];
    assert.equal(kept.length, count, file + ' keeps the status first');
  }
});

test('a problem-report prompt never covers a control', async () => {
  // It covered More → Help at 320 px in the beta 50 release check.
  const code = await source('../components/dashboard/support-reporting.tsx');
  const prompts =
    code.match(/<aside\s[^>]*className="support-report-prompt[^"]*"/g) ?? [];
  assert.equal(prompts.length, 3);
  // Each prompt shares its height while it shows.
  for (const prompt of prompts)
    assert.match(prompt, /ref=\{reservePromptSpace\}/);
  const css = await source('../app/globals.css');
  const space = 'calc\\(var\\(--support-prompt-height, 0px\\) \\+ 30px\\)';
  // Phones: the page ends above the prompt.
  const phone = css.slice(
    css.indexOf('@media (max-width: 680px) {\n  .support-report-prompt {'),
  );
  assert.match(
    phone.slice(0, phone.indexOf('\n}\n')),
    /body:has\(\.support-report-prompt\) \.dashboard\.mobile-app \{\s+height: calc\(100% - var\(--support-prompt-height, 0px\) - 30px\);/,
  );
  // Wider windows: the page scrolls on past it, and focus stops above it.
  const wide = css.slice(
    css.indexOf(
      '@media (min-width: 681px) {\n  html:has(.support-report-prompt)',
    ),
  );
  assert.match(
    wide,
    new RegExp(
      `^[^}]+scroll-padding-bottom: ${space};\\s+\\}\\s+body:has\\(\\.support-report-prompt\\) \\{\\s+padding-bottom: ${space};`,
    ),
  );
  // A browser notice (a ResizeObserver loop) carries no thrown error and raises no prompt.
  assert.match(
    code,
    /event instanceof ErrorEvent && event\.error != null\)\s+recordSupportIssue\('ui'\)/,
  );
});

const readiness = () => ({
  warmupStatus: null,
  pendingModel: false,
  requestedModel: false,
  identityVerified: null,
  autopilotPhase: null,
  advertisedCount: '1',
});
test('accepts the six readiness codes, all or none, with exactly the site values (B57)', () => {
  // An older Mac sends none.
  assert.equal(validSupportPreview(preview(), fields(), NOW), true);
  const ok = (codes) => {
    const value = preview();
    Object.assign(value.report.diagnostics, codes);
    return validSupportPreview(value, fields(), NOW);
  };
  assert.equal(ok(readiness()), true);
  for (const warmupStatus of [...warmupStatuses, null])
    assert.equal(ok({ ...readiness(), warmupStatus }), true, warmupStatus);
  for (const autopilotPhase of [...autopilotPhases, null])
    assert.equal(ok({ ...readiness(), autopilotPhase }), true, autopilotPhase);
  for (const advertisedCount of advertisedCounts)
    assert.equal(ok({ ...readiness(), advertisedCount }), true);
  for (const identityVerified of [true, false, null])
    assert.equal(ok({ ...readiness(), identityVerified }), true);
  assert.equal(ok({ ...readiness(), pendingModel: true, requestedModel: true }), true);
  // Any other value, or only some of the six, is not a report this app made.
  for (const bad of [
    { warmupStatus: 'unknown' },
    { warmupStatus: 'optimizing' },
    { pendingModel: null },
    { requestedModel: 'gemma-4-26b-qat-4bit' },
    { identityVerified: 'yes' },
    { autopilotPhase: 'waiting_inventory' },
    { advertisedCount: 3 },
    { advertisedCount: '4' },
    { advertisedCount: null },
  ])
    assert.equal(ok({ ...readiness(), ...bad }), false, JSON.stringify(bad));
  for (const key of readinessKeys) {
    const some = readiness();
    delete some[key];
    assert.equal(ok(some), false, key);
  }
});
