import test from 'node:test';
import assert from 'node:assert/strict';
import { pulseRunStatus } from '../lib/pulse-run-status.ts';
const now = 20000;
const session = {
  id: 83,
  models: ['nemotron'],
  status: 'active',
  startedAt: 18000,
};
const base = () => ({
  at: now,
  mode: 'demand',
  currentModel: 'nemotron',
  currentModels: ['nemotron'],
  busy: false,
  detail: 'Keeping the current model.',
  warmup: { status: 'ready' },
  // run_view (beta 58): demandAuto is only {enabled, runs: []}.
  demandAuto: { enabled: true, runs: [] },
});
// What build 57 still sends: a running trial, its review and a paid alternative.
const legacyTrial = () => ({
  ...base(),
  demandAuto: {
    enabled: true,
    trial: {
      runId: 29,
      model: 'nemotron',
      current: true,
      status: 'running',
      warmSeconds: 600,
      trialMinutes: 20,
    },
    spikeReview: {
      runId: 29,
      status: 'return',
      reason: 'Checking the incumbent.',
    },
    paidAlternative: {
      model: 'gemma',
      eligible: false,
      reason: 'Memory safety margin is not available.',
      at: now,
    },
    runs: [
      {
        id: 29,
        model: 'nemotron',
        decision: {
          explorationTrigger: 'demand_spike',
          reason: 'Sustained exceptional demand.',
          trialResolution: { status: 'inconclusive', reason: 'Old review' },
        },
      },
    ],
  },
});
test('a Manager run reads as a normal run', () => {
  const r = pulseRunStatus(base(), session, now);
  assert.equal(r.label, 'Normal run');
  assert.equal(r.tone, 'normal');
  assert.equal(r.detail, 'Keeping the current model.');
});
test('trial, review and paid-alternative fields from older builds are ignored', () => {
  const r = pulseRunStatus(legacyTrial(), session, now);
  assert.equal(r.label, 'Normal run');
  assert.equal(r.tone, 'normal');
  assert.equal(r.progress, undefined);
  assert.equal(r.reason, undefined);
  assert.equal('alternative' in r, false);
});
test('paused automation has its own label', () => {
  const d = base();
  d.mode = 'observe';
  assert.equal(pulseRunStatus(d, session, now).label, 'Automatic control off');
});
test('queued, switching, recovery and warming override a normal run', () => {
  const d = base();
  d.requestedModel = 'gemma';
  assert.equal(pulseRunStatus(d, session, now).label, 'Switch queued');
  d.busy = true;
  assert.equal(pulseRunStatus(d, session, now).label, 'Switching model');
  d.requestedKind = 'manual-recovery';
  assert.equal(pulseRunStatus(d, session, now).label, 'Restoring model');
  d.busy = false;
  d.requestedModel = null;
  d.warmup.status = 'warming';
  assert.equal(
    pulseRunStatus(d, session, now).label,
    'Model warming / not ready',
  );
});
test('missing, stale or future readings never claim a normal run', () => {
  for (const value of [
    null,
    {},
    { at: NaN },
    { ...base(), at: now - 46 },
    { ...base(), at: now + 6 },
  ])
    assert.equal(
      pulseRunStatus(value, session, now).label,
      'Run status unavailable',
    );
});
test('session transition cannot inherit the last model run classification', () => {
  assert.equal(
    pulseRunStatus(base(), { ...session, models: ['gemma'] }, now).label,
    'Updating run status',
  );
  assert.equal(
    pulseRunStatus(base(), { ...session, startedAt: now + 1 }, now).label,
    'Updating run status',
  );
  assert.equal(
    pulseRunStatus(base(), { ...session, status: 'ended' }, now).label,
    'No active run',
  );
});

test('three-model reporting does not need the optimizer response to describe the run', () => {
  const s = { ...session, models: ['a', 'b', 'c'] };
  const reporting = {
    at: now,
    sessionId: s.id,
    models: s.models,
    managedBy: 'darkbloom',
    automationSupported: false,
    counting: true,
    detail: 'All models loaded; aggregate serving output observed.',
  };
  const badge = pulseRunStatus(null, s, now, reporting);
  assert.equal(badge.label, '3-model monitoring');
  assert.equal(badge.progress, 'Managed by Darkbloom');
  assert.equal(badge.tone, 'normal');
  // Beta 41: say what the Manager runs and how to let it (Jason: "IDK what to do here").
  assert.match(badge.reason, /The Manager runs one model, or a pair without Gemma\./);
  assert.match(
    badge.reason,
    /pick one model in Model controls, then turn the Manager on\./,
  );
  assert.doesNotMatch(badge.reason, /demand-following|combination tests/);
  assert.equal(
    pulseRunStatus(null, s, now, { ...reporting, counting: false }).label,
    '3-model monitoring paused',
  );
  for (const bad of [
    { at: now - 16 },
    { at: now + 6 },
    { sessionId: s.id + 1 },
    { models: ['a', 'a', 'c'] },
    { models: ['a', 'b', 'd'] },
    { counting: 'yes' },
    { managedBy: 'bloom' },
    { automationSupported: true },
  ])
    assert.equal(
      pulseRunStatus(null, s, now, { ...reporting, ...bad }).label,
      'Run status unavailable',
    );
  assert.equal(
    pulseRunStatus(null, { ...s, status: 'ended' }, now, reporting).label,
    'Run status unavailable',
  );
});
