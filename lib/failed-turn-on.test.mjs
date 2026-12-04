// The Control tab opens on "couldn't turn on" only after a turn-on that failed: the page side of
// native/test_optimizer_control.py test_only_a_failed_on_is_flagged_not_a_live_blocker. Phase
// 'blocked' alone is not enough, a live problem (a model catalog that won't read) reads it too.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { failedTurnOn, validOptimizerControl } from './optimizer-control.ts';

const state = (automatic) => ({
  at: 1_790_000_000,
  controlVersion: 'v',
  currentModel: null,
  actualMode: 'observe',
  providerRunning: true,
  hasSavedPlan: true,
  firstPlan: false,
  selected: [],
  demandPolicy: {},
  models: [],
  automatic,
});

const failed = {
  mode: 'manual',
  phase: 'blocked',
  detail: 'Warmup ended before readiness. Try turning on again.',
  canEnable: true,
  intentId: 'aa929747-67d4-4c78-9b3d-0cd8f5741c1d',
  failedOn: true,
  blocker: { code: 'timeout', action: 'retry' },
};

test('a turn-on that failed is the one thing the landing opens on', () => {
  const s = state(failed);
  assert.ok(validOptimizerControl(s));
  assert.equal(failedTurnOn(s), true);
});

test('a live problem reads blocked but is not a failed turn-on', () => {
  const live = state({
    mode: 'manual',
    phase: 'blocked',
    detail: 'Refresh the model catalog before turning On.',
    canEnable: false,
    blocker: { code: 'catalog', action: 'retry' },
  });
  assert.ok(validOptimizerControl(live));
  assert.equal(failedTurnOn(live), false);
  // The record of an earlier On (intentId) stays after it ages out; only failedOn says "failed".
  const aged = state({ ...live.automatic, intentId: failed.intentId });
  assert.equal(failedTurnOn(aged), false);
});

test('nothing else lands: no state, Manual, preparing or on', () => {
  assert.equal(failedTurnOn(null), false);
  for (const phase of ['manual', 'starting', 'waiting', 'active']) {
    assert.equal(failedTurnOn(state({ ...failed, phase })), false, phase);
  }
  assert.equal(failedTurnOn(state({ ...failed, mode: 'on' })), false);
  assert.equal(failedTurnOn(state({ ...failed, failedOn: false })), false);
});

test('failedOn is a flag, nothing else', () => {
  assert.ok(!validOptimizerControl(state({ ...failed, failedOn: 'yes' })));
  assert.ok(validOptimizerControl(state({ ...failed, failedOn: undefined })));
});

test('the page lands on a failed turn-on, not on the bare blocked phase', () => {
  const source = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  assert.match(source, /const blockedLanding =\s*failedTurnOn\(state\) &&/);
});
