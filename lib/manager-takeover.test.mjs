// Manager takes over from any selection (Andrew, Oct 10): the page side of
// native/test_manager_takeover.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { takeoverLine, validOptimizerControl } from './optimizer-control.ts';

const takeover = {
  target: 'gemma-4-26b-qat-4bit',
  label: 'Gemma 4 26B',
  detail: 'Switching to Gemma 4 26B alone…',
};

const state = (automatic, manager = null) => ({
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
  manager,
});

test('a selection the Manager cannot hold leaves the button enabled with its target', () => {
  const s = state({ mode: 'manual', phase: 'manual', detail: '', canEnable: true, takeover });
  assert.ok(validOptimizerControl(s));
  assert.equal(takeoverLine(s), null); // the sub-line shows only while it happens
  assert.ok(!validOptimizerControl(state({ ...s.automatic, takeover: { target: 1 } })));
});

test('the sub-line says what the Manager does while it takes over', () => {
  const turning = state({
    mode: 'on',
    phase: 'waiting',
    detail: 'Checking readiness before turning On.',
    canEnable: false,
    intentId: 'x',
    takeover,
  });
  assert.equal(takeoverLine(turning), 'Switching to Gemma 4 26B alone…');
  const running = state(
    { mode: 'on', phase: 'active', detail: '', canEnable: false },
    { takeover: { target: takeover.target, detail: takeover.detail, at: 1 } },
  );
  assert.equal(takeoverLine(running), 'Switching to Gemma 4 26B alone…');
  assert.equal(
    takeoverLine(state({ mode: 'on', phase: 'active', detail: '', canEnable: false }, {})),
    null,
  );
});

test('the Manager button shows the takeover line', () => {
  const source = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  assert.match(source, /<small>\{takeover \?\? 'Keeps the best model running'\}<\/small>/);
});
