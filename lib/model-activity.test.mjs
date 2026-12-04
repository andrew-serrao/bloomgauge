import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './optimizer-manager' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { modelActivity, switchTime } = await import('./model-activity.ts');
const { readManager } = await import('./optimizer-manager.ts');
const { manualBlocker, readRefusal, validManualControl } =
  await import('./manual-control.ts');
const { modelLabel } = await import('./model-label.ts');

const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'qwen3.5-35b-a3b';
const now = 1_790_000_000;
const label = modelLabel;

// GET /api/model-control on a running Mac, nothing happening (native/optimizer.py manual_snapshot).
const control = (extra = {}) => ({
  at: now,
  session: 'session',
  mode: 'demand',
  currentModel: GEMMA,
  switching: false,
  switchingModel: null,
  switchingBy: null,
  switchingSince: null,
  switchEstimateSeconds: null,
  managerPick: null,
  queuedModel: null,
  requestedKind: null,
  busyKind: null,
  busyReason: null,
  canCancel: false,
  status: 'optimizing',
  detail: 'Holding home model.',
  models: [
    {
      id: GEMMA,
      name: 'Gemma 4 26B',
      available: true,
      canStart: false,
      startReason: null,
      canSwitch: true,
      switchReason: null,
      requiresRuntimeVerification: false,
    },
    {
      id: QWEN,
      name: 'Qwen 3.5 35B',
      available: true,
      canStart: false,
      startReason: null,
      canSwitch: true,
      switchReason: null,
      requiresRuntimeVerification: false,
    },
  ],
  providerControl: {
    status: 'running',
    version: 'v1',
    model: GEMMA,
    detail: 'Running',
    canStart: false,
    canStop: true,
    canEnableEndpoint: false,
    selectionActionSupported: true,
    endpointSetupRequired: false,
  },
  ...extra,
});
const managerView = (extra = {}) =>
  readManager({
    strategy: 'manager',
    active: true,
    action: 'hold',
    home: { model: GEMMA, source: 'history', usdPerHour: 0.096 },
    pinned: false,
    ...extra,
  });

test('the new status fields are read, and an older backend without them still is', () => {
  assert.ok(validManualControl(control()));
  const older = control();
  for (const key of [
    'switchingBy',
    'switchingSince',
    'switchEstimateSeconds',
    'managerPick',
    'requestedKind',
    'busyKind',
    'busyReason',
  ])
    delete older[key];
  assert.ok(validManualControl(older));
  assert.equal(validManualControl(control({ switchingSince: 'soon' })), false);
  assert.equal(validManualControl(control({ busyReason: 3 })), false);
});

test('holding home: says the Manager keeps it loaded and why, and a pick can go ahead', () => {
  const a = modelActivity({
    control: control(),
    manager: managerView(),
    label,
    now,
  });
  assert.equal(
    a.line,
    'The Manager is keeping Gemma 4 26B loaded (the best-paying model on this Mac)',
  );
  assert.equal(a.busy, false);
  assert.equal(a.tone, 'good');
  const network = modelActivity({
    control: control(),
    manager: managerView({ home: { model: GEMMA, source: 'network' } }),
    label,
    now,
  });
  assert.match(network.line, /\(the best model on Macs like yours\)$/);
  const pinned = modelActivity({
    control: control(),
    manager: managerView({
      pinned: true,
      home: { model: GEMMA, source: 'manual' },
    }),
    label,
    now,
  });
  assert.equal(
    pinned.line,
    'The Manager is keeping your pick, Gemma 4 26B, running',
  );
});

test('other Manager states use the Manager card’s own headline', () => {
  const a = modelActivity({
    control: control({ currentModel: QWEN }),
    manager: managerView({
      excursion: { target: QWEN, startedAt: now - 600 },
    }),
    label,
    now,
  });
  assert.equal(
    a.line,
    'Manager · Trying Qwen 3.5 35B A3B while the network favours it',
  );
  assert.equal(a.busy, false);
});

test('Manager off, or no manager view: nothing to add', () => {
  assert.equal(modelActivity({ control: control(), label, now }).line, '');
  assert.equal(
    modelActivity({
      control: control(),
      manager: managerView({ active: false }),
      label,
      now,
    }).line,
    '',
  );
  assert.equal(modelActivity({ control: null, label, now }).busy, false);
});

test('a Manager switch: who, to what, about how long; a pick waits', () => {
  const switching = control({
    switching: true,
    switchingModel: QWEN,
    switchingBy: 'manager',
    switchingSince: now - 30,
    switchEstimateSeconds: 150,
  });
  const a = modelActivity({
    control: switching,
    manager: managerView(),
    label,
    now,
  });
  assert.equal(
    a.line,
    'The Manager is switching to Qwen 3.5 35B A3B · back to work in about 2 min',
  );
  assert.equal(a.busy, true);
  assert.equal(a.tone, 'working');
  assert.equal(a.wait, 'Wait for this switch to finish');
  assert.equal(a.hint, 'You can pick a model when it finishes.');
  // The same model again: a restart (stall recovery, a reload).
  assert.match(
    modelActivity({
      control: { ...switching, switchingModel: GEMMA },
      label,
      now,
    }).line,
    /^The Manager is restarting Gemma 4 26B/,
  );
});

test('your own pick switching, and one made under the Manager', () => {
  const mine = modelActivity({
    control: control({
      switching: true,
      switchingModel: QWEN,
      switchingBy: 'you',
      switchingSince: now - 10,
      mode: 'observe',
    }),
    label,
    now,
  });
  assert.equal(
    mine.line,
    'Switching to your pick, Qwen 3.5 35B A3B · just started',
  );
  assert.equal(mine.wait, 'Switch in progress');
  const queued = modelActivity({
    control: control({
      queuedModel: QWEN,
      requestedKind: 'manual',
      managerPick: QWEN,
      mode: 'observe',
    }),
    label,
    now,
  });
  assert.equal(
    queued.line,
    'Your switch to Qwen 3.5 35B A3B is queued; it becomes your pick',
  );
  assert.equal(queued.busy, true);
  const restore = modelActivity({
    control: control({ queuedModel: GEMMA, requestedKind: 'restore' }),
    label,
    now,
  });
  assert.equal(
    restore.line,
    'BloomGauge is about to switch back to Gemma 4 26B',
  );
});

test('Start or Stop Darkbloom in progress', () => {
  const a = modelActivity({
    control: control({
      providerControl: { ...control().providerControl, operationPending: true },
    }),
    label,
    now,
  });
  assert.equal(a.line, 'Waiting for Darkbloom…');
  assert.equal(a.busy, true);
});

test('a readiness check or a command: short wait, no queued switch mentioned', () => {
  const a = modelActivity({
    control: control({
      busyKind: 'warmup',
      busyReason:
        'BloomGauge is checking that gemma is warm. Try again in a few seconds.',
    }),
    manager: managerView(),
    label,
    now,
  });
  assert.equal(a.line, 'Checking that Gemma 4 26B is warm');
  assert.equal(a.busy, true);
  assert.equal(a.hint, 'Try again in a few seconds.');
  assert.doesNotMatch(a.line + a.hint, /queued/);
  const update = modelActivity({
    control: control({ busyKind: 'update' }),
    label,
    now,
  });
  assert.equal(update.line, 'BloomGauge is preparing an update');
  assert.equal(update.tone, 'attention');
});

test('switch time: estimate left, almost ready, longer than usual, or time so far', () => {
  assert.equal(
    switchTime(now - 60, 360, now),
    ' · back to work in about 5 min',
  );
  assert.equal(switchTime(now - 100, 150, now), ' · almost ready');
  assert.equal(
    switchTime(now - 900, 150, now),
    ' · taking longer than usual (15 min so far)',
  );
  assert.equal(switchTime(now - 180, null, now), ' · started 3 min ago');
  assert.equal(switchTime(null, 150, now), '');
});

test('the blocker is the backend’s specific words, never "cancel the queued switch" by default', () => {
  const busy = control({
    busyKind: 'warmup',
    busyReason:
      'BloomGauge is checking that gemma is warm. Try again in a few seconds.',
  });
  assert.equal(
    manualBlocker(busy, QWEN, now),
    'BloomGauge is checking that gemma is warm. Try again in a few seconds.',
  );
  const switching = control({
    switching: true,
    switchingModel: QWEN,
    busyReason:
      'The Manager is switching to qwen. You can pick a model when it finishes.',
  });
  assert.equal(
    manualBlocker(switching, GEMMA, now),
    'The Manager is switching to qwen. You can pick a model when it finishes.',
  );
  // An older backend: the old words.
  assert.equal(
    manualBlocker(
      control({ switching: true, busyReason: undefined }),
      GEMMA,
      now,
    ),
    'Waiting for the current model command to finish.',
  );
  assert.equal(manualBlocker(control(), QWEN, now), null);
});

test('a busy refusal (409, code busy) is told apart from other refusals', () => {
  assert.deepEqual(
    readRefusal(
      409,
      { error: 'The Manager is switching to qwen.', code: 'busy' },
      'fallback',
    ),
    { message: 'The Manager is switching to qwen.', busy: true },
  );
  assert.deepEqual(readRefusal(400, { error: 'Select a model.' }, 'fallback'), {
    message: 'Select a model.',
    busy: false,
  });
  // A 409 without the code (a proxy, an older route) is an ordinary refusal.
  assert.equal(readRefusal(409, { error: 'x' }, 'fallback').busy, false);
  assert.deepEqual(readRefusal(503, null, 'fallback'), {
    message: 'fallback',
    busy: false,
  });
});
