import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  keepReadablePlan,
  readOptimizerResponse,
  readRunView,
  savedPlanUnreadable,
  validOptimizerResponse,
  withoutInvalidHistory,
} from '../lib/optimizer-response.ts';
import { pulseRunStatus } from '../lib/pulse-run-status.ts';

const snapshot = () => ({
  at: 100,
  mode: 'observe',
  status: 'ready',
  detail: 'Recording observations',
  selected: ['model-a'],
  busy: false,
  canManage: true,
  controlVersion: 'revision',
  models: [
    {
      id: 'model-a',
      name: 'Model A',
      available: true,
      evidence: {
        hours: 4,
        usd: 0.6,
        usdPerHour: 0.15,
        timeSlots: [{ weekend: false, hour: 12, hours: 4, usdPerHour: 0.15 }],
      },
    },
  ],
  pairResults: [],
  events: [{ at: 99, detail: 'Provider became busy' }],
  warmup: { status: 'ready', detail: 'Ready for work' },
});

test('optimizer response preserves legitimate empty and unknown evidence', () => {
  assert.equal(validOptimizerResponse(snapshot()), true);
  const value = snapshot();
  value.models[0].evidence = { usdPerHour: null, hours: 0 };
  assert.equal(validOptimizerResponse(value), true);
  value.models = [];
  assert.equal(validOptimizerResponse(value), true);
});

test('incomplete success payloads cannot replace the ready optimizer', () => {
  for (const value of [
    null,
    {},
    { ...snapshot(), models: null },
    { ...snapshot(), selected: 'model-a' },
    { ...snapshot(), events: [null] },
    { ...snapshot(), controlVersion: null },
  ]) {
    assert.equal(validOptimizerResponse(value), false);
  }
});

test('malformed nested model and pair evidence is rejected before rendering', () => {
  const malformed = [
    { models: [{ id: 'a', name: 'A', available: true, evidence: null }] },
    {
      models: [
        { id: 'a', name: 'A', available: true, evidence: { timeSlots: {} } },
      ],
    },
    { pairResults: { id: 'pair' } },
    {
      pairResults: [
        { id: 'pair', name: 'Pair', evidence: { perModel: { a: null } } },
      ],
    },
  ];
  for (const changed of malformed)
    assert.equal(validOptimizerResponse({ ...snapshot(), ...changed }), false);
});

const demand = () => ({
  at: 100,
  enabled: true,
  scanAt: 100,
  scanStatus: 'ready',
  reason: 'Comparing',
  currentModel: 'a',
  target: null,
  policy: {
    minRunMinutes: 60,
    confirmationMinutes: 10,
    maxSwitchesPerDay: 4,
    maxDowntimeMinutes: 20,
    memoryHeadroomGB: 2,
    managerStrategy: 1,
    managerExcursions: 1,
  },
  planningMinutes: 60,
  baseline: null,
  limits: {
    switchesUsed: 0,
    switchLimit: 4,
    downtimeMinutesUsed: 0,
    downtimeMinutesLimit: 20,
    nextRunAt: 100,
  },
  opportunities: [],
  runs: [],
  confirmation: null,
});
test('recorded decision history rejects malformed containers', () => {
  const entry = {
    id: 1,
    at: 90,
    updated: 100,
    observedSeconds: 10,
    mode: 'demand',
    model: 'a',
    target: 'b',
    phase: 'waiting',
    code: 'memory',
    reason: 'Waiting for memory',
    sourceAt: 95,
    confirmationSeconds: 300,
    requiredSeconds: 300,
  };
  const execution = {
    at: 100,
    fresh: true,
    interruptBusy: true,
    windowHours: 24,
    current: entry,
    history: [entry],
    totals: [{ code: 'memory', seconds: 10 }],
  };
  const base = {
    ...snapshot(),
    mode: 'demand',
    demandAuto: { ...demand(), execution },
  };
  assert.equal(validOptimizerResponse(base), true);
  for (const change of [
    { history: [null] },
    { fresh: 'true' },
    { current: { ...entry, reason: [] } },
    { totals: [{ code: 'memory', seconds: NaN }] },
  ])
    assert.equal(
      validOptimizerResponse({
        ...base,
        demandAuto: {
          ...base.demandAuto,
          execution: { ...execution, ...change },
        },
      }),
      false,
    );
});
test('demand mode accepts empty evidence and rejects malformed live decision containers', () => {
  const valid = { ...snapshot(), mode: 'demand', demandAuto: demand() };
  assert.equal(validOptimizerResponse(valid), true);
  for (const changed of [
    { limits: { ...demand().limits, switchesUsed: {} } },
    { limits: {} },
    { planningMinutes: null },
    { scanAt: null },
    { target: {} },
    { policy: { ...demand().policy, memoryHeadroomGB: 0 } },
    { confirmation: { model: 'b', seconds: {}, samples: 2 } },
    { opportunities: [{}] },
    { runs: [{}] },
  ])
    assert.equal(
      validOptimizerResponse({
        ...valid,
        demandAuto: { ...demand(), ...changed },
      }),
      false,
    );
});

test('sections, policy keys and run fields from builds before 58 are ignored, even malformed', () => {
  // Build 57 (still on Andrew's Mac while 58 is tested) sends the demand-following fields.
  const legacy = {
    ...demand(),
    policy: {
      ...demand().policy,
      managerStrategy: 0,
      improvementPercent: 20,
      planningMinutes: 60,
      targetUsdPerHour: 5,
      baselineLearningEnabled: 7,
      trialMinutes: 'soon',
    },
    savedPolicy: { ...demand().policy, protectUsdPerHour: 0.2 },
    trial: { runId: 'x' },
    fallback: [],
    spikeReview: { rateBasis: 'per_request' },
    paidAlternative: { model: '' },
    earningsTarget: { highEarnings: { rates: [1, 2, 3, 4, 5] } },
    preferredReturn: 1,
    baselineLearning: { enabled: 'yes' },
    dataGathering: { active: 'yes' },
    explorationTrigger: 3,
    economicRevision: [],
    limits: { ...demand().limits, sampling: { minutesUsed: -1 } },
    opportunities: [
      {
        model: 'b',
        selected: true,
        current: false,
        eligible: false,
        reason: 'Holding',
        signal: { status: 'normal', load: 2, pressure: 1 },
        outboundSeconds: 70,
        returnSeconds: 70,
        extraMemoryGB: 1,
        costScope: 'model',
        kind: 7,
        spike: 'yes',
        learning: { qualified: 'no' },
        historyWeight: 'x',
        fallbackPreferred: 1,
        selectionReason: [],
        trialCooldownUntil: 'later',
      },
    ],
    runs: [
      {
        id: 1,
        at: 90,
        model: 'b',
        result: 'switched',
        downtime: 70,
        decision: {
          kind: 'explore',
          reason: 'Trial',
          candidate: {},
          planningMinutes: 'soon',
          outcome: { runId: 'x' },
          trialResolution: 5,
        },
      },
    ],
  };
  const value = { ...snapshot(), mode: 'demand', demandAuto: legacy };
  assert.equal(validOptimizerResponse(value), true);
  const read = readOptimizerResponse(value);
  assert.deepEqual(read.unreadable, []);
  assert.equal(read.value.demandAuto.opportunities.length, 1);
  assert.equal(read.value.demandAuto.runs.length, 1);
});
test('resume controls reject malformed reasons and incomplete available states', () => {
  const resume = {
    hasSavedPlan: true,
    available: true,
    currentModel: 'model-a',
    selectedCount: 2,
    availableCount: 2,
    reason: null,
  };
  assert.equal(
    validOptimizerResponse({ ...snapshot(), resumeDemand: resume }),
    true,
  );
  assert.equal(
    validOptimizerResponse({
      ...snapshot(),
      resumeDemand: { ...resume, available: false, currentModel: null },
    }),
    true,
  );
  // A paused manager holding one model can resume with it alone (optimizer.py).
  assert.equal(
    validOptimizerResponse({
      ...snapshot(),
      resumeDemand: { ...resume, selectedCount: 1, availableCount: 1 },
    }),
    true,
  );
  for (const changed of [
    { reason: {} },
    { currentModel: null },
    { available: 'yes' },
    { selectedCount: -1 },
    { availableCount: 0 },
    { availableCount: 1.5 },
    { hasSavedPlan: false },
  ])
    assert.equal(
      validOptimizerResponse({
        ...snapshot(),
        resumeDemand: { ...resume, ...changed },
      }),
      false,
    );
});

test('multi-model reporting has its own validated aggregate status', () => {
  const reporting = {
    at: 100,
    sessionId: 7,
    models: ['a', 'b', 'c'],
    managedBy: 'darkbloom',
    automationSupported: false,
    counting: true,
    detail: 'Aggregate work',
  };
  assert.equal(validOptimizerResponse({ ...snapshot(), reporting }), true);
  for (const bad of [
    { models: ['a', 'a', 'c'] },
    { models: ['a'] },
    { managedBy: 'bloom' },
    { counting: 1 },
    { automationSupported: true },
    { at: NaN },
  ])
    assert.equal(
      validOptimizerResponse({
        ...snapshot(),
        reporting: { ...reporting, ...bad },
      }),
      false,
    );
});

test('retained economic confirmation validates paused and ready response fields', () => {
  const confirmation = {
    model: 'b',
    seconds: 160,
    samples: 4,
    since: 10,
    requiredSeconds: 300,
    status: 'paused',
    reason: 'Waiting for fresh demand.',
    expiresAt: 150,
  };
  const value = {
    ...snapshot(),
    mode: 'demand',
    demandAuto: { ...demand(), confirmation },
  };
  assert.ok(validOptimizerResponse(value));
  assert.ok(
    validOptimizerResponse({
      ...value,
      demandAuto: {
        ...value.demandAuto,
        confirmation: {
          ...confirmation,
          status: 'ready',
          seconds: 300,
          reason: 'Needs 40 MB more memory.',
          expiresAt: null,
        },
      },
    }),
  );
  for (const change of [
    { status: 'ready' },
    { status: 'switched' },
    { reason: [] },
    { reason: '' },
    { expiresAt: -1 },
    { expiresAt: NaN },
    { seconds: -1 },
  ])
    assert.equal(
      validOptimizerResponse({
        ...value,
        demandAuto: {
          ...value.demandAuto,
          confirmation: { ...confirmation, ...change },
        },
      }),
      false,
      JSON.stringify(change),
    );
});
test('a stall-recovery restart in the run history does not block the optimizer page', () => {
  const restart = {
    id: 131,
    at: 100,
    model: 'a',
    result: 'switched',
    downtime: 72,
    decision: {
      kind: 'recovery',
      reason: 'Restarting the provider on the same model for a fresh session.',
      stall: { model: 'a', silenceSeconds: 480, demandHeld: true },
    },
  };
  const base = {
    ...snapshot(),
    mode: 'demand',
    demandAuto: { ...demand(), runs: [restart] },
  };
  assert.equal(validOptimizerResponse(base), true);
  for (const decision of [
    null,
    { ...restart.decision, kind: 5 },
    { ...restart.decision, reason: [] },
  ])
    assert.equal(
      validOptimizerResponse({
        ...base,
        demandAuto: { ...base.demandAuto, runs: [{ ...restart, decision }] },
      }),
      false,
    );
});

test('one malformed history row is dropped instead of blanking the optimizer page', () => {
  const good = {
    id: 1,
    at: 100,
    model: 'a',
    result: 'switched',
    downtime: 5,
    decision: { kind: 'recovery', reason: 'Restart' },
  };
  const bad = { ...good, id: 'two', decision: null };
  const base = snapshot();
  const value = {
    ...base,
    mode: 'demand',
    events: [...base.events, { at: 1, detail: 'ok' }, { at: 'soon' }],
    demandAuto: { ...demand(), runs: [good, bad] },
  };
  assert.equal(validOptimizerResponse(value), false);
  const cleaned = withoutInvalidHistory(value);
  assert.equal(validOptimizerResponse(cleaned), true);
  assert.deepEqual(cleaned.demandAuto.runs, [good]);
  assert.equal(cleaned.events.length, base.events.length + 1);
  assert.equal(withoutInvalidHistory(null), null);
});

test('the run chip reads the real view=run payload from collector.run_view', () => {
  // Generated by native/test_collector.py (run_view_outputs): two readings of the manager
  // holding its home model. From beta 58 demandAuto is only {enabled, runs: []}.
  const [hold, trial] = JSON.parse(
    readFileSync(
      new URL('./optimizer_run_view_fixture.json', import.meta.url),
      'utf8',
    ),
  );
  for (const value of [hold, trial]) {
    // The view sends a slice of demandAuto, which the full-page validator refuses.
    assert.equal(validOptimizerResponse(value), false);
    assert.equal(readRunView(value), value);
  }
  const session = {
    id: 7,
    models: trial.currentModels,
    status: 'active',
    startedAt: trial.at - 3600,
  };
  const now = trial.at + 1;
  const held = pulseRunStatus(readRunView(hold), session, now);
  assert.equal(held.label, 'Normal run');
  assert.equal(held.detail, hold.detail);
  for (const value of [hold, trial])
    assert.deepEqual(Object.keys(value.demandAuto).sort(), ['enabled', 'runs']);
  // Trial fields an older build sent are never read (test_pulse_run_status.mjs).
  const second = pulseRunStatus(readRunView(trial), session, now);
  assert.equal(second.label, 'Normal run');
  assert.equal(second.progress, undefined);
  assert.equal('alternative' in second, false);
  for (const bad of [
    null,
    [],
    {},
    { ...trial, at: 'now' },
    { ...trial, mode: 1 },
  ])
    assert.equal(readRunView(bad), null);
});

test('one malformed optional section is dropped and named; the rest of the page renders', () => {
  const base = { ...snapshot(), mode: 'demand', demandAuto: demand() };
  const whole = readOptimizerResponse(base);
  assert.deepEqual(whole.unreadable, []);
  assert.equal(validOptimizerResponse(whole.value), true);
  const read = readOptimizerResponse({
    ...base,
    warmup: { status: 3 },
    reporting: { at: 1 },
    models: [...base.models, { id: 'odd', evidence: null }],
    demandAuto: {
      ...demand(),
      trial: { runId: 'x' },
      spikeReview: { runId: 1, rateBasis: 'per_request' },
      savedPolicy: { managerStrategy: 2 },
      limits: { ...demand().limits, sampling: { minutesUsed: -1 } },
      opportunities: [{ model: 'b', signal: {} }, {}],
    },
  });
  // The trial, its review and learning time (builds before 58) are not read, so not named.
  assert.deepEqual(read.unreadable.sort(), [
    'multi-model reporting',
    'some model comparisons',
    'some model evidence',
    'the saved plan',
    'warm-up status',
  ]);
  assert.equal(validOptimizerResponse(read.value), true);
  assert.deepEqual(
    read.value.models.map((m) => m.id),
    ['model-a'],
  );
  assert.equal(read.value.warmup, undefined);
  assert.equal(read.value.demandAuto.savedPolicy, undefined);
  assert.equal(read.value.demandAuto.policy.minRunMinutes, 60);
  assert.equal(read.value.demandAuto.limits.switchLimit, 4);
});

test('a failed cache cleanup says whether it still blocks; a bad value drops the memory section alone', () => {
  const base = { ...snapshot(), mode: 'demand', demandAuto: demand() };
  const failed = {
    status: 'failed',
    code: 'cache-permission',
    detail: 'Enable cache cleanup in Model & service details on Control → Now.',
    at: 90,
  };
  // Builds before this one send no `blocking`; the page then keeps showing the failure.
  for (const blocking of [false, true, undefined]) {
    const read = readOptimizerResponse({
      ...base,
      memory: { cacheRecovery: { ...failed, blocking } },
    });
    assert.deepEqual(read.unreadable, []);
    assert.equal(read.value.memory.cacheRecovery.blocking, blocking);
  }
  const bad = readOptimizerResponse({
    ...base,
    memory: { cacheRecovery: { ...failed, blocking: 'no' } },
  });
  assert.deepEqual(bad.unreadable, ['memory status']);
  assert.equal(bad.value.memory, undefined);
  assert.equal(validOptimizerResponse(bad.value), true);
});

test('a plan that cannot render is dropped alone; missing response fields still fail', () => {
  const base = { ...snapshot(), mode: 'demand' };
  const read = readOptimizerResponse({
    ...base,
    demandAuto: {
      ...demand(),
      policy: { ...demand().policy, memoryHeadroomGB: 0 },
    },
  });
  assert.deepEqual(read.unreadable, ['the automatic plan']);
  assert.equal(read.value.demandAuto, undefined);
  assert.equal(read.value.selected[0], 'model-a');
  for (const value of [
    null,
    {},
    { ...base, models: null },
    { ...base, mode: 'sometimes' },
    { ...base, busy: 'no' },
  ])
    assert.equal(readOptimizerResponse(value), null);
});

test('values the backend sends today are read: a paused manager with one model', () => {
  const read = readOptimizerResponse({
    ...snapshot(),
    mode: 'observe',
    resumeDemand: {
      hasSavedPlan: true,
      available: true,
      currentModel: 'model-a',
      selectedCount: 1,
      availableCount: 1,
      reason: null,
    },
    demandAuto: { ...demand(), kind: 'home' },
  });
  assert.deepEqual(read.unreadable, []);
  assert.equal(read.value.resumeDemand.availableCount, 1);
  assert.equal(read.value.demandAuto.kind, 'home');
});

test('lists at or over the backend limits are clamped, not rejected', () => {
  const entry = (id) => ({
    id,
    at: 90,
    updated: 100,
    observedSeconds: 10,
    mode: 'demand',
    model: 'a',
    target: null,
    phase: 'waiting',
    code: 'memory',
    reason: 'Waiting for memory',
    sourceAt: 95,
    confirmationSeconds: 0,
    requiredSeconds: 300,
  });
  const history = Array.from({ length: 31 }, (_, i) => entry(31 - i));
  const execution = {
    at: 100,
    fresh: true,
    interruptBusy: true,
    windowHours: 24,
    current: history[0],
    history,
    totals: [],
  };
  const value = {
    ...snapshot(),
    mode: 'demand',
    demandAuto: { ...demand(), execution },
  };
  assert.equal(validOptimizerResponse(value), false);
  const read = readOptimizerResponse(value);
  assert.deepEqual(read.unreadable, []);
  assert.equal(validOptimizerResponse(read.value), true);
  const kept = read.value.demandAuto.execution.history;
  assert.equal(kept.length, 30);
  assert.equal(kept[0].id, 31); // newest first
  // The input is not modified.
  assert.equal(value.demandAuto.execution.history.length, 31);
});

test('dropped history rows are named but never count toward a validation report', () => {
  const base = { ...snapshot(), mode: 'demand', demandAuto: demand() };
  assert.equal(readOptimizerResponse(base).reportable, false);
  // Old-format switch runs and activity events were tolerated before (Sep 26 run 131).
  const history = readOptimizerResponse({
    ...base,
    events: [...base.events, { kind: 1 }],
    demandAuto: { ...demand(), runs: [{ id: 131, model: 'a' }] },
  });
  assert.deepEqual(history.unreadable.sort(), [
    'some activity',
    'some switch history',
  ]);
  assert.equal(history.reportable, false);
  // Any other dropped part still counts.
  const plan = readOptimizerResponse({
    ...base,
    events: [...base.events, { kind: 1 }],
    warmup: { status: 3 },
  });
  assert.equal(plan.reportable, true);
});

test('a dropped plan section keeps its last readable value and locks saving', () => {
  const saved = { ...demand().policy, managerStrategy: 1 };
  const good = readOptimizerResponse({
    ...snapshot(),
    mode: 'demand',
    demandAuto: { ...demand(), savedPolicy: saved, manager: { active: true } },
  });
  assert.deepEqual(good.unreadable, []);
  assert.equal(savedPlanUnreadable(good.unreadable), false);
  // The whole plan drops: the manager view and the saved plan stay as last read.
  const whole = readOptimizerResponse({
    ...snapshot(),
    mode: 'demand',
    demandAuto: {
      ...demand(),
      policy: { ...demand().policy, memoryHeadroomGB: 0 },
    },
  });
  assert.equal(whole.value.demandAuto, undefined);
  const kept = keepReadablePlan(whole.value, whole.unreadable, good.value);
  assert.equal(kept.demandAuto, good.value.demandAuto);
  assert.equal(savedPlanUnreadable(whole.unreadable), true);
  // Only the saved plan drops: the editor must not fall back to the live policy.
  const part = readOptimizerResponse({
    ...snapshot(),
    mode: 'demand',
    demandAuto: {
      ...demand(),
      reason: 'Newer',
      savedPolicy: { managerStrategy: 2 },
    },
  });
  assert.deepEqual(part.unreadable, ['the saved plan']);
  const merged = keepReadablePlan(part.value, part.unreadable, good.value);
  assert.deepEqual(merged.demandAuto.savedPolicy, saved);
  assert.equal(merged.demandAuto.reason, 'Newer');
  assert.equal(validOptimizerResponse(merged), true);
  assert.equal(savedPlanUnreadable(part.unreadable), true);
  // A plan that is simply absent (not dropped) is not brought back.
  const none = readOptimizerResponse({ ...snapshot(), mode: 'observe' });
  assert.equal(
    keepReadablePlan(none.value, none.unreadable, good.value).demandAuto,
    undefined,
  );
  // Nothing to keep before the first readable plan.
  assert.equal(
    keepReadablePlan(part.value, part.unreadable, null),
    part.value,
  );
});
