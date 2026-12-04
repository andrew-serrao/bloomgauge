// The menu bar panel's page logic (lib/menubar-panel.ts, 1.62): the read it validates, the
// numbers it draws, what is applied now, the line and the request behind each tap. The words and
// the requests are the app's own (lib/mode-confirm.ts, native/mode_confirm.py); these tests pin
// that the panel asks for exactly them, and that it never asks when the app would not.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const panel = await import('./menubar-panel.ts');
const { forgetModelNames, rememberModelNames } =
  await import('./model-label.ts');
const mc = await import('./mode-confirm.ts');
const { manualRequestKey } = await import('./manual-control.ts');
const { CACHE_PERMISSION_OPEN_MS, cachePermissionOpenKey } =
  await import('./cache-permission.ts');
const {
  AUTOPILOT_PATH,
  CONTROL_PATH,
  FIRST_MANAGER,
  LOST_TEXT,
  MODEL_PATH,
  PERMISSION_TEXT,
  STOP_TEXT,
  UNCONFIRMED_TEXT,
  appliedOf,
  barsView,
  busyNow,
  endTrial,
  failureText,
  headerOf,
  isLost,
  isNoop,
  lineOf,
  modelName,
  modelRows,
  money,
  nowText,
  panelKind,
  panelWindow,
  readPanel,
  refreshRequest,
  requestOf,
  restartModel,
  servingSet,
  stopHold,
  toneOf,
  trialOf,
  trialText,
} = panel;

const NOW = 1_000_000;
const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'qwen3.5-9b';
const BONSAI = 'ternary-bonsai-2-9b';
const NAMES = {
  [GEMMA]: 'Gemma 4 26B',
  [QWEN]: 'Qwen 3.5 9B',
  [BONSAI]: 'Ternary Bonsai 2 9B',
};
const name = (id) => NAMES[id] ?? id;

/** GET /api/optimizer/control, as much of it as the panel reads. */
function control(over = {}, manager = {}) {
  return {
    at: NOW - 1,
    controlVersion: 'cv-1',
    providerVersion: 'pv-1',
    currentModel: GEMMA,
    actualMode: 'demand',
    providerRunning: true,
    hasSavedPlan: true,
    firstPlan: false,
    selected: [GEMMA, QWEN],
    demandPolicy: {},
    models: [],
    automatic: {
      mode: 'on',
      phase: 'active',
      detail: 'Manager on.',
      canEnable: true,
    },
    manager: {
      at: NOW - 1,
      active: true,
      home: GEMMA,
      pinned: false,
      ...manager,
    },
    ...over,
  };
}
const off = (over = {}) =>
  control(
    {
      automatic: {
        mode: 'manual',
        phase: 'manual',
        detail: 'Manual: the models you chose.',
        canEnable: true,
      },
      manager: { at: NOW - 1, active: false, home: GEMMA, pinned: false },
      ...over,
    },
    {},
  );

const row = (id, over = {}) => ({
  id,
  name: NAMES[id],
  available: true,
  canStart: true,
  startReason: null,
  canSwitch: true,
  switchReason: null,
  requiresRuntimeVerification: false,
  downloaded: true,
  ...over,
});
/** GET /api/model-control, as much of it as the panel reads. */
function manual(over = {}, provider = {}) {
  return {
    at: NOW - 1,
    session: 'session-1',
    mode: 'manual',
    currentModel: GEMMA,
    models: [row(GEMMA), row(QWEN), row(BONSAI)],
    switching: false,
    canCancel: false,
    status: 'ok',
    detail: '',
    providerControl: {
      status: 'running',
      version: 'pv-1',
      model: GEMMA,
      detail: '',
      canStart: false,
      canStop: true,
      canEnableEndpoint: false,
      selectionActionSupported: true,
      ...provider,
    },
    ...over,
  };
}
const autopilot = (over = {}) => ({
  enrolled: false,
  canJoin: true,
  joinNote: null,
  ...over,
});
const none = { values: null, failed: false };
const ctx = (ask, over = {}) => {
  const control_ = over.control === undefined ? control() : over.control;
  const manual_ = over.manual === undefined ? manual() : over.manual;
  const state = appliedOf(
    control_,
    manual_,
    over.autopilot ?? autopilot(),
    NOW,
  );
  return {
    applied: over.applied ?? state.applied,
    control: control_,
    manual: manual_,
    now: NOW,
    name,
  };
};

test('the bars window is the Overview choice the panel can draw, else 12', () => {
  assert.equal(panelWindow(null), 12);
  assert.equal(panelWindow(''), 12);
  assert.equal(panelWindow('6'), 6);
  assert.equal(panelWindow('24'), 24);
  assert.equal(panelWindow('1'), 12); // 5-minute bars are Overview's
  assert.equal(panelWindow('168'), 12);
  assert.equal(panelWindow('x'), 12);
  // The key is Overview's own.
  assert.match(
    read('./hourly-earnings.ts'),
    /overviewHourlyKey = 'bloom\.overview-hourly\.v1'/,
  );
  assert.equal(panel.HOURLY_KEY, 'bloom.overview-hourly.v1');
});

const reply = (over = {}) => ({
  at: NOW,
  glance: {
    state: 'earning',
    icon: 'plain',
    title: 'Serving',
    pace: '$0.097/hr · last job 2 min ago',
    today: '$1.84',
  },
  earnings: {
    status: 'ok',
    today: 1.84,
    balance: 75.82,
    rate: 0.097,
    hour: 996_400,
    bars: [
      { at: 992_800, usd: 0.1 },
      { at: 996_400, usd: null },
    ],
  },
  ...over,
});

test('readPanel takes the collector reply as sent and nothing partial', () => {
  const got = readPanel(reply());
  assert.equal(got.glance.title, 'Serving');
  assert.equal(got.earnings.today, 1.84);
  assert.deepEqual(got.earnings.bars[1], { at: 996_400, usd: null });
  // An answer without a glance still reads (the collector says null until it can).
  assert.equal(readPanel(reply({ glance: null })).glance, null);
  for (const broken of [
    null,
    [],
    {},
    reply({ at: 'now' }),
    reply({ glance: { ...reply().glance, state: 'dancing' } }),
    reply({ glance: { ...reply().glance, icon: 'sparkle' } }),
    reply({ glance: { ...reply().glance, title: 7 } }),
    reply({ earnings: { ...reply().earnings, today: '1.84' } }),
    reply({ earnings: { ...reply().earnings, status: 3 } }),
    reply({ earnings: { ...reply().earnings, bars: [{ at: 1, usd: 'x' }] } }),
    reply({
      earnings: {
        ...reply().earnings,
        bars: Array(25).fill({ at: 1, usd: 0 }),
      },
    }),
  ])
    assert.equal(readPanel(broken), null);
});

test('money and Now are written as Overview writes them', () => {
  assert.equal(money(1.84), '$1.84');
  assert.equal(money(0), '$0.00');
  assert.equal(money(75.82), '$75.82');
  assert.equal(money(0.061), '$0.061');
  assert.equal(money(0.0034), '$0.0034');
  assert.equal(money(0.0999), '$0.10');
  assert.equal(money(null), '—');
  assert.equal(money(Number.NaN), '—');
  assert.equal(nowText(0.097), '9.70¢/h');
  assert.equal(nowText(0), '0.00¢/h'); // idle is 0, not unknown
  assert.equal(nowText(0.0004), '0.04¢/h');
  assert.equal(nowText(0.097, 'dollars'), '$0.097/h');
  assert.equal(nowText(null), '—');
  // The one money format: the same two number formats as the dashboard's money().
  const shared = read('../components/dashboard/shared.tsx');
  assert.match(shared, /minimumSignificantDigits: 2/);
  assert.match(shared, /n === 0 \|\| Math\.abs\(n\) >= 0\.1/);
});

test('the bars are confirmed dollars per clock hour, a gap is not zero', () => {
  const bars = [
    { at: 0, usd: 0.1 },
    { at: 3600, usd: 0 },
    { at: 7200, usd: null },
    { at: 10800, usd: 0.05 },
  ];
  const got = barsView(bars, 10800, 'en-US');
  assert.deepEqual(
    got.map((b) => b.ratio),
    [1, 0, 0, 0.5],
  );
  assert.deepEqual(
    got.map((b) => b.current),
    [false, false, false, true],
  );
  assert.equal(got[3].label, 'This hour so far');
  assert.equal(got[3].caption, 'This hour so far · $0.050');
  assert.match(got[0].caption, / · \$0\.10$/);
  assert.match(got[2].caption, / · no reading$/);
  // Without the collector's hour the last bar is the one under way.
  assert.equal(barsView(bars, null).at(-1).current, true);
  assert.deepEqual(barsView([], null), []);
  assert.equal(barsView([{ at: 0, usd: 0 }], null)[0].ratio, 0);
});

test('a half-hour clock labels its half hours', () => {
  const [bar] = barsView([{ at: 1800 + 3600 * 5, usd: 1 }], 0, 'en-US');
  assert.match(bar.label, /:30/);
});

test('names: the catalog name, a pair joined, base reward', () => {
  forgetModelNames();
  assert.equal(modelName('gemma-4-26b-qat-4bit'), 'Gemma 4 26B');
  rememberModelNames([{ id: 'x-1', name: 'Fancy One 9B' }]);
  assert.equal(modelName('x-1'), 'Fancy One 9B');
  assert.equal(
    modelName(`@combo:${JSON.stringify([GEMMA, 'qwen3.5-9b'])}`),
    'Gemma 4 26B + Qwen 3.5 9B',
  );
  assert.equal(modelName('base_reward'), 'Base reward');
  forgetModelNames();
});

test('servingSet: what Darkbloom advertises, else the current model', () => {
  assert.deepEqual(servingSet(null), []);
  assert.deepEqual(servingSet(manual()), [GEMMA]);
  assert.deepEqual(servingSet({ ...manual(), servingModels: [GEMMA, QWEN] }), [
    GEMMA,
    QWEN,
  ]);
  assert.deepEqual(
    servingSet({ ...manual(), servingModels: [], currentModel: null }),
    [],
  );
  // The app's own function reads the same field.
  assert.match(
    read('../components/dashboard/manual-models-menu.tsx'),
    /servingModels\?: unknown/,
  );
});

test('applied: the Manager, Manual, a pin, Autopilot, as Control > Now reads them', () => {
  const m = appliedOf(control(), manual(), autopilot(), NOW);
  assert.equal(m.mode, 'manager');
  assert.equal(m.applied.home, GEMMA);
  assert.deepEqual(m.applied.serving, [GEMMA]);
  assert.equal(m.applied.running, true);
  assert.equal(m.stale, false);

  const mm = appliedOf(off(), manual(), autopilot(), NOW);
  assert.equal(mm.mode, 'manual');
  assert.equal(mm.applied.managerBlock, null); // it can come on

  // A pin (the Manager on, your model kept) reads as Manual.
  assert.equal(
    appliedOf(control({}, { pinned: true }), manual(), autopilot(), NOW).mode,
    'manual',
  );
  // A Change-model pick still switching reads as the Manager (it is a trip).
  assert.equal(
    appliedOf(
      off({
        manager: {
          at: NOW - 1,
          active: false,
          home: GEMMA,
          pick: QWEN,
          pickTrialHours: 0,
        },
      }),
      manual(),
      autopilot(),
      NOW,
    ).mode,
    'manager',
  );
  // Autopilot wins.
  const a = appliedOf(control(), manual(), autopilot({ enrolled: true }), NOW);
  assert.equal(a.mode, 'autopilot');
  assert.equal(a.applied.enrolled, true);
  // Join is offered only when the Mac can and there is no note instead.
  assert.equal(
    appliedOf(off(), manual(), autopilot(), NOW).applied.canJoin,
    true,
  );
  assert.equal(
    appliedOf(off(), manual(), autopilot({ joinNote: 'Update Darkbloom' }), NOW)
      .applied.canJoin,
    false,
  );
  assert.equal(appliedOf(off(), manual(), null, NOW).applied.canJoin, false);
});

test('applied: several served models, a stopped Mac, a stale status', () => {
  const several = appliedOf(
    off(),
    { ...manual(), servingModels: [GEMMA, QWEN] },
    autopilot(),
    NOW,
  );
  assert.deepEqual(several.applied.serving, [GEMMA, QWEN]);
  const stopped = appliedOf(
    off(),
    manual({}, { status: 'stopped', canStop: false }),
    autopilot(),
    NOW,
  );
  assert.equal(stopped.applied.running, false);
  const stale = appliedOf(off({ at: NOW - 60 }), manual(), autopilot(), NOW);
  assert.equal(stale.stale, true);
  assert.equal(stale.applied.home, null); // a summary this old is not read
  assert.equal(appliedOf(null, null, null, NOW).stale, true);
  assert.equal(appliedOf(null, null, null, NOW).mode, 'manual');
});

test('applied: why the Manager cannot come on is its own line', () => {
  const blocked = appliedOf(
    off({
      automatic: {
        mode: 'manual',
        phase: 'manual',
        detail: 'Manual mode. Choose one model to turn the Manager on.',
        canEnable: false,
      },
    }),
    manual(),
    autopilot(),
    NOW,
  );
  assert.match(blocked.applied.managerBlock, /Choose one model/);
  // A first plan the Manager can start with is no block.
  const first = appliedOf(
    off({
      firstPlan: true,
      hasSavedPlan: false,
      automatic: {
        mode: 'manual',
        phase: 'manual',
        detail: '',
        canEnable: true,
      },
    }),
    manual(),
    autopilot(),
    NOW,
  );
  assert.equal(first.applied.firstPlan, true);
  assert.equal(first.applied.managerBlock, null);
});

test('which panel: starting, not set up, stopped, or the whole one', () => {
  assert.equal(panelKind(null, null, NOW), 'starting');
  assert.equal(panelKind(readPanel(reply()), null, NOW), 'ready');
  assert.equal(panelKind(null, manual(), NOW), 'ready');
  assert.equal(
    panelKind(null, manual({}, { status: 'stopped' }), NOW),
    'stopped',
  );
  assert.equal(
    panelKind(null, manual({}, { status: 'unavailable' }), NOW),
    'setup',
  );
  // Nothing newer than half a minute is drawn: the service stopped answering, so it reads as
  // starting, and a stale "stopped" is not trusted.
  const old = NOW - 31;
  assert.equal(
    panelKind(readPanel(reply({ at: old })), manual({ at: old }), NOW),
    'starting',
  );
  assert.equal(
    panelKind(readPanel(reply({ at: old })), manual({ at: NOW - 1 }), NOW),
    'ready',
  );
  assert.equal(
    panelKind(
      readPanel(reply()),
      manual({ at: old }, { status: 'stopped' }),
      NOW,
    ),
    'ready',
  );
  assert.equal(
    panelKind(readPanel(reply({ at: NOW - 30 })), null, NOW),
    'ready',
  );
  // Just after the panel opens the page lets last time's reading stand until a new one lands.
  assert.equal(
    panelKind(
      readPanel(reply({ at: old })),
      manual({ at: old }),
      NOW,
      Infinity,
    ),
    'ready',
  );
  assert.equal(
    panelKind(
      readPanel(reply({ at: old })),
      manual({ at: old }, { status: 'stopped' }),
      NOW,
      Infinity,
    ),
    'stopped',
  );
});

test('a trial: with the Manager on or off, going back, until you end it', () => {
  const summary = (state) =>
    appliedOf(state, manual(), autopilot(), NOW).summary;
  const withTrial = control(
    { currentModel: QWEN },
    {
      excursion: {
        target: QWEN,
        kind: 'manual-trial',
        from: GEMMA,
        until: NOW + 11 * 60,
        startedAt: NOW - 60,
      },
    },
  );
  const t = trialOf(withTrial, summary(withTrial));
  assert.deepEqual(t, {
    model: QWEN,
    home: GEMMA,
    until: NOW + 660,
    ending: false,
    starting: false,
  });
  assert.equal(
    trialText(t, name, NOW),
    'Qwen 3.5 9B · back to Gemma 4 26B in 11 m',
  );
  assert.equal(
    trialText({ ...t, until: null }, name, NOW),
    'Qwen 3.5 9B · until you end it',
  );
  assert.equal(
    trialText({ ...t, ending: true }, name, NOW),
    'Qwen 3.5 9B · going back to Gemma 4 26B',
  );
  assert.match(
    trialText({ ...t, starting: true }, name, NOW),
    /^Switching for a trial/,
  );
  // Not a trial once another model serves, as the app's banner.
  const moved = control({ currentModel: BONSAI }, withTrial.manager);
  assert.equal(trialOf(moved, summary(moved)), null);
  // A trip a switch rule started is the rule's to end.
  const rule = control(
    { currentModel: QWEN },
    { excursion: { target: QWEN, kind: 'rule' } },
  );
  assert.equal(trialOf(rule, summary(rule)), null);
  // With the Manager off: the control status's manualTrial.
  const manualTrial = off({
    currentModel: QWEN,
    manualTrial: {
      model: QWEN,
      from: GEMMA,
      hours: 1,
      startedAt: NOW - 5,
      until: NOW + 3600,
    },
  });
  assert.deepEqual(trialOf(manualTrial, summary(manualTrial)), {
    model: QWEN,
    home: GEMMA,
    until: NOW + 3600,
    ending: false,
    starting: false,
  });
  const starting = off({
    currentModel: GEMMA,
    manualTrial: { model: QWEN, from: GEMMA, hours: 1 },
  });
  assert.equal(trialOf(starting, summary(starting)).starting, true);
  assert.equal(trialOf(null, null), null);
  assert.equal(trialOf(control(), summary(control())), null);
});

test("the header says the menu's own words, never its own", () => {
  const glance = readPanel(reply()).glance;
  const base = {
    kind: 'ready',
    glance,
    switching: false,
    serving: [GEMMA],
    trial: null,
    name,
    now: NOW,
  };
  assert.deepEqual(headerOf(base), {
    head: 'Serving',
    sub: 'Gemma 4 26B',
    tone: 'ok',
  });
  assert.equal(
    headerOf({ ...base, serving: [GEMMA, QWEN] }).sub,
    'Gemma 4 26B + Qwen 3.5 9B',
  );
  assert.equal(headerOf({ ...base, switching: true }).sub, '');
  assert.equal(headerOf({ ...base, switching: true }).tone, 'work');
  // The menu has no word for a switch: the readout's own ("Going back") or "Switching".
  assert.equal(headerOf({ ...base, switching: true }).head, 'Switching');
  assert.equal(
    headerOf({ ...base, switching: true, liveHead: 'Going back' }).head,
    'Going back',
  );
  assert.equal(
    headerOf({ ...base, switching: false, liveHead: 'Going back' }).head,
    'Serving',
  );
  assert.equal(headerOf({ ...base, glance: null }).head, 'Checking…');
  assert.equal(
    headerOf({
      ...base,
      kind: 'stopped',
      glance: { ...glance, title: 'Stopped · by you', state: 'paused' },
    }).sub,
    '',
  );
  assert.equal(
    headerOf({ ...base, kind: 'starting' }).head,
    'Starting BloomGauge…',
  );
  assert.equal(
    headerOf({ ...base, kind: 'setup', glance: null }).sub,
    'Setup happens in the app',
  );
  const trial = {
    model: QWEN,
    home: GEMMA,
    until: NOW + 660,
    ending: false,
    starting: false,
  };
  assert.match(
    headerOf({ ...base, trial }).sub,
    /Qwen 3\.5 9B · back to Gemma 4 26B in 11 m/,
  );
  for (const [state, tone] of [
    ['earning', 'ok'],
    ['serving', 'ok'],
    ['idle', 'gold'],
    ['problem', 'red'],
    ['paused', 'off'],
    ['unknown', 'off'],
  ])
    assert.equal(toneOf({ ...glance, state }, false), tone);
  assert.equal(toneOf(null, false), 'off');
});

test('the model list: downloaded and not retired, the running one marked, an estimate each', () => {
  const m = manual({
    models: [
      row(GEMMA),
      row(QWEN),
      row(BONSAI, { available: false, reason: 'Needs 28.7 GB' }),
      row('gone', { retired: true }),
      row('elsewhere', { downloaded: false }),
    ],
  });
  const applied = appliedOf(control(), m, autopilot(), NOW).applied;
  const estimates = mc.estimatesRead([
    { id: GEMMA, incomeNext8h: { usdPerWarmHour: 0.097 } },
    { id: QWEN, observed: { usdPerWarmHour: 0.09, warmHours: 4 } },
  ]);
  const rows = modelRows(m, applied, estimates, name);
  assert.deepEqual(
    rows.map((r) => [r.id, r.on, r.home, r.blocked, r.estimate]),
    [
      // Redesign pass 2: estimates in ≈¢/h (lib/mode-confirm.ts estimateLabel).
      [GEMMA, true, true, null, '≈9.7¢/h · your forecast'],
      [QWEN, false, false, null, '≈9.0¢/h · your past pay'],
      [BONSAI, false, false, 'Needs 28.7 GB', ''],
    ],
  );
  assert.equal(modelRows(m, applied, none, name)[0].estimate, '');
  assert.equal(modelRows(null, applied, none, name).length, 0);
  // Under Manual nothing is "home".
  const manualApplied = appliedOf(off(), m, autopilot(), NOW).applied;
  assert.equal(modelRows(m, manualApplied, none, name)[0].home, false);
});

test('model list: two Gemma 4 26B builds read apart (a tester, Nov 11)', () => {
  const m = manual({
    models: [row('gemma-4-26b'), row(GEMMA), row(QWEN)],
  });
  const applied = appliedOf(control(), m, autopilot(), NOW).applied;
  const same = (id) =>
    id.startsWith('gemma-4-26b') ? 'Gemma 4 26B' : name(id);
  assert.deepEqual(
    modelRows(m, applied, none, same).map((r) => r.name),
    ['Gemma 4 26B', 'Gemma 4 26B QAT 4-bit', name(QWEN)],
  );
  // One Gemma listed: its one short name, as before.
  const one = manual({ models: [row(GEMMA), row(QWEN)] });
  assert.equal(modelRows(one, applied, none, same)[0].name, 'Gemma 4 26B');
});

test('busy: a switch, a command or a queued pick holds picks', () => {
  assert.equal(busyNow(null), false);
  assert.equal(busyNow(manual()), false);
  assert.equal(busyNow(manual({ switching: true })), true);
  assert.equal(busyNow(manual({ queuedModel: QWEN })), true);
  assert.equal(busyNow(manual({}, { operationPending: true })), true);
  assert.equal(
    busyNow(
      manual({
        selectionResult: {
          id: 'a',
          model: QWEN,
          status: 'working',
          detail: '',
          at: NOW,
          kind: 'switch',
        },
      }),
    ),
    true,
  );
  assert.equal(
    busyNow(
      manual({
        selectionResult: {
          id: 'a',
          model: QWEN,
          status: 'completed',
          detail: '',
          at: NOW,
          kind: 'switch',
        },
      }),
    ),
    false,
  );
});

test("under Manual a model tap is the Manual pick, with the app's words", () => {
  const c = ctx(null, { control: off() });
  const line = lineOf({ kind: 'model', id: QWEN }, c);
  assert.equal(line.ready, true);
  assert.equal(line.text, `Run Qwen 3.5 9B. ${mc.RESTART}`);
  const sent = requestOf({ kind: 'model', id: QWEN }, c, 'req-1');
  assert.equal(sent.path, CONTROL_PATH);
  assert.equal(sent.action, 'optimizer');
  assert.deepEqual(sent.body, {
    action: 'confirm-mode',
    requestId: 'req-1',
    mode: 'manual',
    expectedControl: 'cv-1',
    expectedProvider: 'pv-1',
    expectedSession: 'session-1',
    verifyRuntime: false,
    models: [QWEN],
    runFor: 0,
  });
  // The model that runs alone is no change: no bar, nothing to send.
  assert.equal(lineOf({ kind: 'model', id: GEMMA }, c), null);
  assert.equal(isNoop({ kind: 'model', id: GEMMA }, c), true);
  assert.equal(isNoop({ kind: 'model', id: QWEN }, c), false);
});

test('a model that needs runtime verification says so to the Mac', () => {
  const m = manual({
    models: [row(GEMMA), row(QWEN, { requiresRuntimeVerification: true })],
  });
  const c = ctx(null, { control: off(), manual: m });
  assert.equal(
    requestOf({ kind: 'model', id: QWEN }, c, 'r').body.verifyRuntime,
    true,
  );
  assert.equal(
    requestOf({ kind: 'model', id: GEMMA }, c, 'r').body.verifyRuntime,
    false,
  );
});

test('under the Manager a model tap runs it as your pick', () => {
  const c = ctx(null);
  const ask = { kind: 'model', id: QWEN };
  const line = lineOf(ask, c);
  assert.equal(line.ready, true);
  assert.equal(
    line.text,
    `Run Qwen 3.5 9B. The Manager moves to it and won’t switch away. ${mc.RESTART}`,
  );
  assert.deepEqual(requestOf(ask, c, 'req-2').body, {
    action: 'confirm-mode',
    requestId: 'req-2',
    mode: 'manager',
    expectedControl: 'cv-1',
    home: QWEN,
    expectedProvider: 'pv-1',
  });
  // The Manager's own model, or what runs, is no change.
  assert.equal(isNoop({ kind: 'model', id: GEMMA }, c), true);
});

test('on a trial or a rule trip the home row goes back to it (Andrew, 1.62.1)', () => {
  // Andrew picked Qwen as a trial with Gemma home: tapping Gemma in the panel was dropped as "no
  // change" because the panel never told Change model a trip can be ended.
  const serving = manual({ currentModel: QWEN }, { model: QWEN });
  const home = { kind: 'model', id: GEMMA };
  for (const excursion of [
    { target: QWEN, kind: 'manual-trial', from: GEMMA, startedAt: NOW - 60 },
    { target: QWEN, kind: 'rule', from: GEMMA, startedAt: NOW - 60 },
  ]) {
    const c = ctx(null, {
      control: control({ currentModel: QWEN }, { excursion }),
      manual: serving,
    });
    assert.equal(c.applied.endable, true);
    const line = lineOf(home, c);
    assert.equal(line.ready, true);
    assert.equal(line.text, `Go back to Gemma 4 26B now. ${mc.RESTART}`);
    assert.equal(isNoop(home, c), false);
    assert.deepEqual(requestOf(home, c, 'req-3').body, {
      action: 'confirm-mode',
      requestId: 'req-3',
      mode: 'manager',
      expectedControl: 'cv-1',
      change: GEMMA,
      expectedProvider: 'pv-1',
    });
    // Another model is still the usual trip, with the home staying home.
    assert.match(lineOf({ kind: 'model', id: BONSAI }, c).text, /^Run Ternary/);
  }
  // Away from home on something the Manager started itself (no hand exit), or an ended trip:
  // the home row is still no change.
  const evidence = ctx(null, {
    control: control(
      { currentModel: QWEN },
      { excursion: { target: QWEN, kind: 'evidence', from: GEMMA } },
    ),
    manual: serving,
  });
  assert.equal(evidence.applied.endable, false);
  assert.equal(isNoop(home, evidence), true);
});

test('a pick the model controls would refuse is shown, not sent', () => {
  const m = manual({
    models: [
      row(GEMMA),
      row(QWEN, {
        canSwitch: false,
        switchReason: 'Qwen 3.5 9B needs 28.7 GB. 27.4 GB is free.',
      }),
    ],
  });
  const c = ctx(null, { control: off(), manual: m });
  const line = lineOf({ kind: 'model', id: QWEN }, c);
  assert.deepEqual(line, {
    text: 'Qwen 3.5 9B needs 28.7 GB. 27.4 GB is free.',
    ready: false,
  });
  // While a switch runs the pick waits for it (the model controls' own busy words).
  const busy = ctx(null, {
    control: off(),
    manual: manual({ switching: true, busyReason: 'A switch is running.' }),
  });
  assert.deepEqual(lineOf({ kind: 'model', id: QWEN }, busy), {
    text: 'A switch is running.',
    ready: false,
  });
});

test('nothing is sent on a status that is too old to act on', () => {
  const c = ctx(null, { control: off({ at: NOW - 60 }) });
  const line = lineOf({ kind: 'model', id: QWEN }, c);
  assert.equal(line.ready, false);
  const staleManual = ctx(null, {
    control: off(),
    manual: manual({ at: NOW - 60 }),
  });
  assert.equal(lineOf({ kind: 'model', id: QWEN }, staleManual).ready, false);
  assert.equal(lineOf({ kind: 'stop' }, staleManual).ready, false);
  assert.equal(lineOf({ kind: 'restart' }, staleManual).ready, false);
});

test('while Autopilot owns the models a pick says so and waits', () => {
  const c = ctx(null, { autopilot: autopilot({ enrolled: true }) });
  assert.deepEqual(lineOf({ kind: 'model', id: QWEN }, c), {
    text: mc.AUTOPILOT_FIRST,
    ready: false,
  });
  assert.deepEqual(lineOf({ kind: 'mode', mode: 'manual' }, c), {
    text: mc.AUTOPILOT_FIRST,
    ready: false,
  });
  assert.equal(isNoop({ kind: 'mode', mode: 'autopilot' }, c), true); // already on
});

test("modes: Manager off, Manager on, Autopilot, with the app's words and requests", () => {
  // Manager -> Manual: the running model keeps running.
  const m = ctx(null);
  const toManual = lineOf({ kind: 'mode', mode: 'manual' }, m);
  assert.deepEqual(toManual, {
    text: 'Turn the Manager off. Gemma 4 26B keeps running: nothing restarts.',
    ready: true,
  });
  assert.deepEqual(requestOf({ kind: 'mode', mode: 'manual' }, m, 'r').body, {
    action: 'confirm-mode',
    requestId: 'r',
    mode: 'manual',
    expectedControl: 'cv-1',
    expectedProvider: 'pv-1',
    expectedSession: 'session-1',
    verifyRuntime: false,
    models: [GEMMA],
    runFor: 0,
  });
  // Manual -> Manager.
  const o = ctx(null, { control: off() });
  const toManager = lineOf({ kind: 'mode', mode: 'manager' }, o);
  assert.equal(toManager.ready, true);
  assert.match(toManager.text, /^Turn the Manager on\./);
  const body = requestOf({ kind: 'mode', mode: 'manager' }, o, 'r').body;
  assert.equal(body.mode, 'manager');
  assert.equal(body.change, undefined);
  assert.equal(body.models, undefined); // no first plan: the panel never sends one
  // Manual -> Autopilot is Autopilot's own Join request.
  const join = requestOf({ kind: 'mode', mode: 'autopilot' }, o, 'rid');
  assert.deepEqual(join, {
    path: AUTOPILOT_PATH,
    action: 'autopilot',
    body: { action: 'enable', requestId: 'rid' },
  });
  assert.equal(lineOf({ kind: 'mode', mode: 'autopilot' }, o).ready, true);
  // Autopilot can't be joined from here: no bar, the segment is off.
  const cant = ctx(null, {
    control: off(),
    autopilot: autopilot({ canJoin: false }),
  });
  assert.equal(lineOf({ kind: 'mode', mode: 'autopilot' }, cant), null);
  // Tapping the mode that is on changes nothing.
  assert.equal(isNoop({ kind: 'mode', mode: 'manager' }, m), true);
  assert.equal(isNoop({ kind: 'mode', mode: 'manual' }, o), true);
});

test("the Manager's first start is the app's, with its introduction", () => {
  const first = ctx(null, {
    control: off({ firstPlan: true, hasSavedPlan: false }),
  });
  assert.deepEqual(lineOf({ kind: 'mode', mode: 'manager' }, first), {
    text: FIRST_MANAGER,
    ready: false,
  });
  // A Manager that cannot come on says why (confirmText's own line), Confirm off.
  const blocked = ctx(null, {
    control: off({
      automatic: {
        mode: 'manual',
        phase: 'manual',
        detail: 'Choose one model to turn the Manager on.',
        canEnable: false,
      },
    }),
  });
  const line = lineOf({ kind: 'mode', mode: 'manager' }, blocked);
  assert.equal(line.ready, false);
  assert.match(line.text, /Choose one model/);
});

test("Start: the model controls' Start, and the Manager stays as it was (Nov 6)", () => {
  const stoppedManual = manual(
    {},
    { status: 'stopped', canStop: false, canStart: true },
  );
  const c = ctx(null, {
    control: off({ providerRunning: false }),
    manual: stoppedManual,
  });
  const line = lineOf({ kind: 'start', id: GEMMA }, c);
  assert.deepEqual(line, {
    text: 'Start Darkbloom with Gemma 4 26B: a few minutes before work.',
    ready: true,
  });
  // The request: provider-start by the provider's version, to the model controls. No model, no mode.
  assert.deepEqual(requestOf({ kind: 'start', id: GEMMA }, c, 'r'), {
    path: MODEL_PATH,
    action: 'manual-model',
    body: {
      action: 'provider-start',
      requestId: 'r',
      expectedProvider: 'pv-1',
    },
  });
  // With the Manager on, the same words: nothing turns it off.
  const managed = ctx(null, {
    control: control({ providerRunning: false }),
    manual: stoppedManual,
  });
  assert.deepEqual(lineOf({ kind: 'start', id: GEMMA }, managed), line);
  assert.equal(isNoop({ kind: 'start', id: GEMMA }, managed), false);
  // The Mac says Start can't be sent: its words, Confirm off.
  const held = ctx(null, {
    control: off({ providerRunning: false }),
    manual: manual(
      {},
      {
        status: 'stopped',
        canStop: false,
        canStart: false,
        detail: 'Waiting for memory estimates.',
      },
    ),
  });
  assert.deepEqual(lineOf({ kind: 'start', id: GEMMA }, held), {
    text: 'Waiting for memory estimates.',
    ready: false,
  });
});

test("Stop and Restart: the app's confirmation words and its requests", () => {
  const c = ctx(null, { control: off() });
  assert.deepEqual(lineOf({ kind: 'stop' }, c), {
    text: STOP_TEXT,
    ready: true,
  });
  assert.match(STOP_TEXT, /Stop earning on this Mac\?/);
  assert.deepEqual(requestOf({ kind: 'stop' }, c, 'rid'), {
    path: MODEL_PATH,
    action: 'manual-model',
    body: {
      action: 'provider-stop',
      expectedProvider: 'pv-1',
      requestId: 'rid',
    },
  });
  const restart = lineOf({ kind: 'restart' }, c);
  assert.equal(restart.ready, true);
  assert.match(
    restart.text,
    /^Restart Darkbloom on Gemma 4 26B\? The base reward skips about one payment\./,
  );
  assert.deepEqual(requestOf({ kind: 'restart' }, c, 'rid'), {
    path: CONTROL_PATH,
    action: 'optimizer',
    body: { action: 'restart-darkbloom', requestId: 'rid', model: GEMMA },
  });
  assert.equal(restartModel(manual()), GEMMA);
  assert.equal(
    restartModel(manual({ currentModel: QWEN }, { model: null })),
    QWEN,
  );
  assert.equal(
    restartModel(manual({ currentModel: null }, { model: null })),
    null,
  );
  // Not on a stopped or busy Mac.
  const stopped = ctx(null, {
    control: off(),
    manual: manual({}, { status: 'stopped', canStop: false }),
  });
  assert.equal(lineOf({ kind: 'stop' }, stopped).ready, false);
  assert.equal(lineOf({ kind: 'restart' }, stopped).ready, false);
  const switching = ctx(null, {
    control: off(),
    manual: manual({ switching: true }),
  });
  assert.equal(lineOf({ kind: 'stop' }, switching).ready, false);
  // Stop and Restart are never "no change".
  assert.equal(isNoop({ kind: 'stop' }, c), false);
  assert.equal(isNoop({ kind: 'restart' }, c), false);
  // No model to restart: nothing to send.
  assert.equal(
    requestOf(
      { kind: 'restart' },
      ctx(null, { manual: manual({ currentModel: null }, { model: null }) }),
      'r',
    ),
    null,
  );
});

test("End trial and Re-check are the app's own requests", () => {
  assert.deepEqual(endTrial('rid'), {
    path: CONTROL_PATH,
    action: 'optimizer',
    body: { action: 'end-trial', requestId: 'rid' },
  });
  assert.deepEqual(refreshRequest(), {
    path: MODEL_PATH,
    action: 'manual-model',
    body: { action: 'refresh' },
  });
});

test("a refusal reads in the Mac's own words, a lost answer is retried with the same ID", async () => {
  const ap = await import('./autopilot.ts');
  // The Mac's reason, else the page's fallback.
  assert.equal(
    failureText(400, { error: ' Not that model. ' }, 'Could not send.'),
    'Not that model.',
  );
  assert.equal(failureText(500, {}, 'Could not send.'), 'Could not send.');
  assert.equal(failureText(500, null, 'Could not send.'), 'Could not send.');
  // Autopilot owning the models gets Autopilot's own line (nothing was sent).
  assert.equal(
    failureText(
      409,
      { code: 'autopilot', error: 'x', choices: ['disable', 'keep'] },
      'f',
    ),
    ap.REFUSAL_LINE,
  );
  assert.equal(
    failureText(409, { code: 'autopilot', choices: [] }, 'f'),
    ap.RUNNING_LINE,
  );
  // Only a 409 is Autopilot's; the same body on another status reads as an ordinary refusal.
  assert.equal(failureText(400, { code: 'autopilot', error: 'x' }, 'f'), 'x');
  // A lost answer: offline, timeout, a server error, anything that is not a proper Error.
  for (const name of [
    'AbortError',
    'TimeoutError',
    'TypeError',
    'ServerError',
  ]) {
    const error = new Error('x');
    error.name = name;
    assert.equal(isLost(error), true, name);
  }
  assert.equal(isLost('boom'), true);
  assert.equal(isLost(new RangeError('x')), false);
  assert.match(LOST_TEXT, /nothing is sent twice/);
});

test('no control status, no request', () => {
  const c = ctx(null, { control: null });
  assert.equal(requestOf({ kind: 'model', id: QWEN }, c, 'r'), null);
  assert.equal(requestOf({ kind: 'mode', mode: 'manager' }, c, 'r'), null);
  assert.equal(lineOf({ kind: 'model', id: QWEN }, c).ready, false);
});

test('the page logic is pure: no request, no timer, no storage of its own', () => {
  const source = read('./menubar-panel.ts');
  for (const forbidden of [
    'fetch(',
    'setInterval',
    'setTimeout',
    'localStorage',
    'document.',
    'window.',
  ])
    assert.ok(!source.includes(forbidden), forbidden);
});

// ---- Stop waits for what the Manual model controls wait for ----

const RID = '2df771f5-6cb0-45be-8eda-2d0b38c9ad57';
const NOW_MS = NOW * 1000;
/** The page's storage, as stopHold reads it. */
const store =
  (entries = {}) =>
  (key) =>
    entries[key] ?? null;
const stopRecord = (id = RID) =>
  JSON.stringify({
    action: 'provider-stop',
    requestId: id,
    expectedProvider: 'pv-1',
  });
const pickRecord = (id = RID, model = QWEN) =>
  JSON.stringify({
    action: 'select',
    requestId: id,
    model,
    expectedProvider: 'pv-1',
    expectedSession: 'session-1',
    verifyRuntime: false,
  });

test('Stop is held while an earlier request is unconfirmed, as the Manual model controls hold themselves', () => {
  // Nothing recorded: nothing held.
  assert.equal(stopHold(store(), manual(), NOW_MS), null);
  // An earlier Stop the status has not shown yet.
  const recorded = store({ [manualRequestKey]: stopRecord() });
  assert.equal(stopHold(recorded, manual(), NOW_MS), 'unconfirmed');
  // No status yet: the record still holds.
  assert.equal(stopHold(recorded, null, NOW_MS), 'unconfirmed');
  // The status shows it (the app window clears the record only when it next reads): settled.
  const seen = (id) =>
    manual({}, { lastResult: { id, status: 'completed', detail: '' } });
  assert.equal(stopHold(recorded, seen(RID), NOW_MS), null);
  assert.equal(
    stopHold(recorded, seen('another-request'), NOW_MS),
    'unconfirmed',
  );
  // A pick is settled by its own result: the same ID and the same model.
  const pick = store({ [manualRequestKey]: pickRecord() });
  const result = (id, model) =>
    manual({
      selectionResult: {
        id,
        model,
        status: 'completed',
        detail: '',
        at: NOW - 5,
        kind: 'switch',
      },
    });
  assert.equal(stopHold(pick, manual(), NOW_MS), 'unconfirmed');
  assert.equal(stopHold(pick, result(RID, QWEN), NOW_MS), null);
  assert.equal(stopHold(pick, result(RID, GEMMA), NOW_MS), 'unconfirmed');
  assert.equal(
    stopHold(pick, result('another-request', QWEN), NOW_MS),
    'unconfirmed',
  );
  // What is not a request the app wrote is nothing.
  for (const bad of [
    '',
    'null',
    '{}',
    '[]',
    'not json',
    stopRecord('not-a-request-id'),
    JSON.stringify({ action: 'provider-stop', requestId: RID }),
    JSON.stringify({
      action: 'restart',
      requestId: RID,
      expectedProvider: 'pv-1',
    }),
  ])
    assert.equal(
      stopHold(store({ [manualRequestKey]: bad }), manual(), NOW_MS),
      null,
      bad,
    );
});

test('Stop is held while their macOS permission dialog is open, and a record left behind is not', () => {
  const open = (at) => store({ [cachePermissionOpenKey]: String(at) });
  assert.equal(stopHold(open(NOW_MS - 1000), manual(), NOW_MS), 'permission');
  assert.equal(stopHold(open(NOW_MS), manual(), NOW_MS), 'permission');
  // Opened a moment ago by a clock a little ahead of this one: still open.
  assert.equal(stopHold(open(NOW_MS + 2000), manual(), NOW_MS), 'permission');
  // The app quit with the dialog open: the record is old, and means nothing.
  assert.equal(
    stopHold(open(NOW_MS - CACHE_PERMISSION_OPEN_MS + 1), manual(), NOW_MS),
    'permission',
  );
  assert.equal(
    stopHold(open(NOW_MS - CACHE_PERMISSION_OPEN_MS), manual(), NOW_MS),
    null,
  );
  assert.equal(stopHold(open(NOW_MS + 60_000), manual(), NOW_MS), null);
  for (const bad of ['', '0', '-5', 'x', 'NaN', 'Infinity'])
    assert.equal(
      stopHold(store({ [cachePermissionOpenKey]: bad }), manual(), NOW_MS),
      null,
      bad,
    );
  // Both: the unconfirmed request is said first.
  const both = store({
    [manualRequestKey]: stopRecord(),
    [cachePermissionOpenKey]: String(NOW_MS),
  });
  assert.equal(stopHold(both, manual(), NOW_MS), 'unconfirmed');
});

test('a held Stop shows the reason and cannot be confirmed; no other ask is held', () => {
  const c = ctx(null, { control: off() });
  assert.deepEqual(lineOf({ kind: 'stop' }, { ...c, hold: 'unconfirmed' }), {
    text: UNCONFIRMED_TEXT,
    ready: false,
  });
  assert.deepEqual(lineOf({ kind: 'stop' }, { ...c, hold: 'permission' }), {
    text: PERMISSION_TEXT,
    ready: false,
  });
  assert.match(UNCONFIRMED_TEXT, /Open BloomGauge/);
  assert.match(PERMISSION_TEXT, /permission dialog/);
  // No hold, or none given: the app's Stop confirmation, ready.
  for (const free of [{ ...c, hold: null }, c])
    assert.deepEqual(lineOf({ kind: 'stop' }, free), {
      text: STOP_TEXT,
      ready: true,
    });
  // Only Stop is held: the other asks read the same with a hold as without.
  for (const ask of [
    { kind: 'restart' },
    { kind: 'model', id: QWEN },
    { kind: 'start', id: GEMMA },
    { kind: 'mode', mode: 'manager' },
    { kind: 'mode', mode: 'manual' },
  ])
    for (const hold of ['unconfirmed', 'permission'])
      assert.deepEqual(
        lineOf(ask, { ...c, hold }),
        lineOf(ask, c),
        `${ask.kind} ${hold}`,
      );
});

test("the window's permission dialog writes what the panel reads, and the page reads it", () => {
  const dialog = read('../components/dashboard/cache-recovery-permission.tsx');
  const count = (text, part) => text.split(part).length - 1;
  assert.equal(count(dialog, 'markOpen(true)'), 1); // when macOS is asked
  assert.equal(count(dialog, 'markOpen(false)'), 3); // its answer, no way to ask, the component going away
  assert.ok(
    dialog.includes(
      'localStorage.setItem(cachePermissionOpenKey, String(Date.now()))',
    ),
  );
  assert.ok(dialog.includes('localStorage.removeItem(cachePermissionOpenKey)'));
  const page = read('../components/dashboard/menubar-panel.tsx');
  // At every render (the clock's tick keeps it current) and again when Confirm is pressed.
  assert.ok(
    page.includes(
      'hold: visible ? stopHold(stored, manual, now * 1000) : null,',
    ),
  );
  assert.ok(page.includes('hold: stopHold(stored, manual, Date.now()),'));
});
