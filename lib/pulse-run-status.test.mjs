// The Pulse's "Model details" label from the switch readout (1.61 G3): the same kind that
// names the header light and the Control card names the run. The older rules
// (native/test_pulse_run_status.mjs) are unchanged when there is no readout.
import assert from 'node:assert/strict';
import test from 'node:test';
import { pulseRunStatus } from './pulse-run-status.ts';

const now = 20000;
const session = {
  id: 83,
  models: ['nemotron'],
  status: 'active',
  startedAt: 18000,
};
const run = (extra = {}) => ({
  at: now,
  mode: 'demand',
  currentModel: 'nemotron',
  currentModels: ['nemotron'],
  busy: false,
  detail: 'Keeping the current model.',
  warmup: { status: 'ready' },
  demandAuto: { enabled: true, runs: [] },
  ...extra,
});
const label = (value, kind, detail) =>
  pulseRunStatus(value, session, now, undefined, { kind, detail }).label;

test('a switching, restoring, failed, not ready or checking readout names the run', () => {
  assert.equal(label(run(), 'switching'), 'Switching model');
  assert.equal(label(run(), 'restoring'), 'Restoring model');
  assert.equal(label(run(), 'failed'), 'Not ready');
  assert.equal(label(run(), 'notready'), 'Not ready');
  assert.equal(label(run(), 'checking'), 'Checking');
  // Whatever the run view says (or does not say), the readout wins: one answer.
  assert.equal(label(null, 'switching'), 'Switching model');
  assert.equal(
    label(run({ warmup: { status: 'warming' } }), 'notready'),
    'Not ready',
  );
  assert.equal(label(run({ busy: true }), 'notready'), 'Not ready');
});

test('its detail is the readout’s own line, else a plain sentence; never empty', () => {
  const said = pulseRunStatus(run(), session, now, undefined, {
    kind: 'switching',
    detail: 'Waiting for the network (about 30 s). Step 7 of 10',
  });
  assert.equal(
    said.detail,
    'Waiting for the network (about 30 s). Step 7 of 10',
  );
  assert.equal(said.tone, 'notice');
  for (const kind of [
    'switching',
    'restoring',
    'failed',
    'notready',
    'checking',
  ]) {
    const r = pulseRunStatus(run(), session, now, undefined, { kind });
    assert.ok(r.detail.length > 0, kind);
    assert.doesNotMatch(r.detail, /undefined|NaN|null/);
  }
});

test('a ready, done, restored or held readout lets no busy flag or warm-up word say otherwise', () => {
  for (const kind of ['ready', 'done', 'restored', 'held']) {
    const busy = pulseRunStatus(run({ busy: true }), session, now, undefined, {
      kind,
    });
    assert.equal(busy.label, 'Normal run', kind);
    const warming = pulseRunStatus(
      run({ warmup: { status: 'warming', detail: 'Loading' } }),
      session,
      now,
      undefined,
      { kind },
    );
    assert.equal(warming.label, 'Normal run', kind);
  }
});

test('with no readout the older words stay', () => {
  for (const readout of [undefined, null]) {
    assert.equal(
      pulseRunStatus(run({ busy: true }), session, now, undefined, readout)
        .label,
      'Switching model',
    );
    assert.equal(
      pulseRunStatus(
        run({ warmup: { status: 'warming' } }),
        session,
        now,
        undefined,
        readout,
      ).label,
      'Model warming / not ready',
    );
    assert.equal(
      pulseRunStatus(run(), session, now, undefined, readout).label,
      'Normal run',
    );
  }
  // A readout kind this build does not know says nothing: the older rules answer.
  assert.equal(label(run({ busy: true }), 'something-new'), 'Normal run');
});

test('a 3+ model set keeps its monitoring label', () => {
  const many = { ...session, models: ['a', 'b', 'c'] };
  const report = {
    at: now,
    sessionId: 83,
    models: ['a', 'b', 'c'],
    managedBy: 'darkbloom',
    counting: true,
    detail: 'Counting',
    automationSupported: false,
  };
  const r = pulseRunStatus(null, many, now, report, { kind: 'switching' });
  assert.equal(r.label, '3-model monitoring');
});
