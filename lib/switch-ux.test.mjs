// Switching models in one step (Andrew, Oct 2 2026): the page side of native/test_switch_ux.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { turningOn, endTrialRequest } from './optimizer-control.ts';
import {
  manualConsequence,
  OFF_SAFETY_NET,
  manualRequest,
  readManualRequest,
  trialLabel,
  trialText,
  trialCountdown,
  manualTrialBanner,
  validManualTrial,
  TRIAL_HOURS,
} from './manual-control.ts';
import { validOptimizerControl } from './optimizer-control.ts';
import {
  lastExcursionText,
  readManager,
  readManagerSummary,
  trialBanner,
  managerHeadline,
  withSummary,
  TRIAL_KIND,
} from './optimizer-manager.ts';

const fixture = JSON.parse(
  readFileSync(new URL('../native/switch_ux_fixture.json', import.meta.url)),
);
const label = (id) => ({ q38: 'Qwen 3.8 27B', gemma: 'Gemma 4 26B' })[id] ?? id;

// What GET /api/optimizer/control said after Turn off, with the Manager on (the Python test
// checks the live backend still says exactly this).
const afterTurnOff = {
  automatic: {
    ...fixture.automatic,
    detail: 'Darkbloom still offers 4 models.',
  },
  operation: { id: 'x', ...fixture.operation, detail: '' },
};

test('the stuck state: an On Manager that waits is not "turning on" (Oct 2, Andrew)', () => {
  assert.equal(afterTurnOff.automatic.phase, 'waiting');
  assert.equal(turningOn(afterTurnOff), false);
  const starting = { ...afterTurnOff, operation: { status: 'starting' } };
  assert.equal(turningOn(starting), true);
});

const control = {
  at: 1,
  session: 's',
  mode: 'demand',
  currentModel: 'gemma',
  remote: false,
  providerControl: { status: 'running', version: '0.9.17' },
  models: [
    { id: 'gemma', canSwitch: false, afterAutopilot: false },
    {
      id: 'q38',
      canSwitch: false,
      afterAutopilot: true,
      requiresRuntimeVerification: true,
    },
    { id: 'big', canSwitch: false, afterAutopilot: false },
  ],
};

test('Manager on: Try for 1 (default), 2 or 4 h or until I stop; the request carries it', () => {
  assert.deepEqual(TRIAL_HOURS, [1, 2, 4, 0]);
  assert.deepEqual(TRIAL_HOURS.map(trialLabel), [
    '1 h',
    '2 h',
    '4 h',
    'until I stop',
  ]);
  const request = manualRequest(
    control,
    'q38',
    '6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b',
    2,
  );
  assert.equal(request.trialHours, 2);
  assert.equal(manualRequest(control, 'q38', 'id-3').trialHours, undefined); // a pin
  // A lost reply is retried with the same request, trial included.
  assert.deepEqual(readManualRequest(JSON.stringify(request)), request);
  assert.equal(
    readManualRequest(JSON.stringify({ ...request, trialHours: 3 })),
    null,
  );
  const now = new Date(2026, 9, 2, 10, 40).getTime() / 1000;
  assert.match(
    trialText('Qwen 3.8 27B', 'Gemma 4 26B', 2, now),
    /^Try: the Manager runs Qwen 3\.8 27B and keeps it running for 2 hours, then goes back to Gemma 4 26B at 12:40/,
  );
  assert.match(
    trialText('Qwen 3.8 27B', 'Gemma 4 26B', 0, now),
    /until you end it/,
  );
});

test('Off says a failed pick goes back to the model that was running', () => {
  assert.equal(
    OFF_SAFETY_NET,
    'If it can’t load, BloomGauge goes back to the model that was running.',
  );
  // The shared consequence (Why not earning?'s "Try it" too) keeps its words.
  const text = manualConsequence({
    label: 'Qwen 3.8 27B',
    current: 'Gemma 4 26B',
    fit: '',
    stopped: false,
    sameRunning: false,
    setup: false,
    managed: false,
  });
  assert.match(text, /Automatic switching stays off\.$/);
});

const trialView = (extra = {}) =>
  readManager({
    strategy: 'manager',
    active: true,
    home: { model: 'gemma', source: 'history' },
    excursion: {
      target: 'q38',
      from: 'gemma',
      kind: TRIAL_KIND,
      startedAt: 1000,
      maxMinutes: 120,
      until: new Date(2026, 9, 2, 12, 40).getTime() / 1000,
      ...extra,
    },
  });

test('the banner: "Trying Qwen 3.8 · back to Gemma 4 26B at 12:40", End trial until it ends', () => {
  const banner = trialBanner(trialView(), 'q38', label);
  assert.equal(
    banner.title,
    'Trying Qwen 3.8 27B · back to Gemma 4 26B at 12:40 PM',
  );
  assert.equal(banner.ending, false);
  assert.equal(trialBanner(trialView(), 'gemma', label), null); // not serving it any more
  assert.equal(
    trialBanner(trialView({ until: null, maxMinutes: null }), 'q38', label)
      .title,
    'Trying Qwen 3.8 27B until you end it · then back to Gemma 4 26B',
  );
  assert.equal(
    trialBanner(trialView({ endReason: 'you ended it' }), 'q38', label).ending,
    true,
  );
  // Ending waits for the job in flight: it says so, and the headline is under way, not done.
  assert.equal(
    trialBanner(trialView({ endReason: 'you ended it' }), 'q38', label).title,
    'Ending the trial of Qwen 3.8 27B · back to Gemma 4 26B once the current job finishes',
  );
  assert.equal(
    managerHeadline(trialView({ endReason: 'you ended it' }), 'q38', label).tone,
    'working',
  );
  assert.equal(managerHeadline(trialView(), 'q38', label).tone, 'good');
  // An evidence excursion has no trial banner.
  assert.equal(trialBanner(trialView({ kind: null }), 'q38', label), null);
});

test('the 3-second summary keeps the trial fields over the 30-second view', () => {
  const summary = readManagerSummary({
    active: true,
    home: 'gemma',
    pick: null,
    pickTrialHours: null,
    excursion: {
      target: 'q38',
      kind: TRIAL_KIND,
      from: 'gemma',
      maxMinutes: 60,
      until: 5000,
      startedAt: 1400,
    },
  });
  const merged = withSummary(trialView(), summary);
  assert.equal(merged.excursion.until, 5000);
  assert.equal(merged.excursion.from, 'gemma');
  assert.equal(
    readManagerSummary({ pick: 'q38', pickTrialHours: 0 }).pickTrialHours,
    0,
  );
});

test('Last trial: the booked result, else what ended it in one sentence', () => {
  const ended = {
    target: 'q38',
    kind: TRIAL_KIND,
    startedAt: 0,
    endedAt: 7200,
    endReason: 'its 2 hours are up',
    endCode: 'time-up',
  };
  const ex = readManager({
    strategy: 'manager',
    lastExcursion: ended,
  }).lastExcursion;
  assert.match(
    lastExcursionText(ex, label, 7300),
    /^Qwen 3\.8 27B ended at .+: its 2 hours are up\. Pay counted in a few minutes\.$/,
  );
  const booked = readManager({
    strategy: 'manager',
    lastExcursion: {
      ...ended,
      booked: true,
      realizedUsdPerHour: 0.041,
      homeUsdPerHour: 0.052,
    },
  }).lastExcursion;
  assert.equal(
    lastExcursionText(booked, label, 9000),
    'Qwen 3.8 27B: 4.1¢/h over 2 h · staying ≈5.2¢/h',
  );
  const failed = readManager({
    strategy: 'manager',
    lastExcursion: {
      ...ended,
      endCode: 'load-failed',
      endReason:
        'Qwen 3.8 27B couldn’t reload (needed 24.7 GB, 24.6 GB free), so BloomGauge went back to Gemma 4 26B.',
    },
  }).lastExcursion;
  assert.match(
    lastExcursionText(failed, label, 7300),
    /^Qwen 3\.8 27B ended at .+\. Qwen 3\.8 27B couldn’t reload \(needed 24\.7 GB, 24\.6 GB free\), so BloomGauge went back to Gemma 4 26B\.$/,
  );
});

test('Last trial after the gentle retry says it retried once after a minute', () => {
  const retried = readManager({
    strategy: 'manager',
    lastExcursion: {
      target: 'q38',
      kind: TRIAL_KIND,
      startedAt: 0,
      endedAt: 3600,
      endCode: 'load-failed',
      endReason:
        'Qwen 3.8 27B couldn’t reload (needed 24.7 GB, 24.6 GB free); BloomGauge retried once after a minute, then went back to Gemma 4 26B.',
    },
  }).lastExcursion;
  assert.match(
    lastExcursionText(retried, label, 3700),
    /^Qwen 3\.8 27B ended at .+\. Qwen 3\.8 27B couldn’t reload \(needed 24\.7 GB, 24\.6 GB free\); BloomGauge retried once after a minute, then went back to Gemma 4 26B\.$/,
  );
});

test('End trial is one request with its own ID', () => {
  assert.deepEqual(endTrialRequest('id-9'), {
    action: 'end-trial',
    requestId: 'id-9',
  });
});

// Beta 56 (Andrew, Oct 6): a trial runs whatever the Manager mode; with it off, BloomGauge's own
// switch and return. The model card no longer offers it (Why not earning? and the Manager's
// Change model do); the trial's words stay shared.
test('Manager off: a trial says who runs it and when it goes back', () => {
  const card = readFileSync(
    new URL('../components/dashboard/manual-model.tsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(card, /trialOffer|Switch \(stay\)|setTrialHours/);
  // The confirmation says who runs it and when it comes back.
  const now = new Date(2026, 9, 6, 10, 40).getTime() / 1000;
  assert.match(
    trialText('Qwen 3.8 27B', 'Gemma 4 26B', 2, now, false),
    /^Try: BloomGauge runs Qwen 3\.8 27B and keeps it running for 2 hours, then goes back to Gemma 4 26B at 12:40/,
  );
  assert.match(trialText('Qwen 3.8 27B', 'Gemma 4 26B', 2, now), /^Try: the Manager runs/);
  // The engine: no "needs the Manager" refusal; the return goes through the normal queue.
  const engine = readFileSync(
    new URL('../native/manual_selection.py', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(engine, /A trial needs the Manager on/);
  assert.match(engine, /o\.state\['manualTrial'\] = \{/);
  const optimizer = readFileSync(
    new URL('../native/optimizer.py', import.meta.url),
    'utf8',
  );
  assert.match(optimizer, /def manual_trial_tick\(self, now, settings, live\):/);
  assert.match(optimizer, /requestedKind='manual-trial-return'/);
  assert.doesNotMatch(optimizer, /threading\.Timer\([^)]*trial/);
});

test('the countdown line: "Trying Qwen 3.8 · back to Gemma in 1 h 20 m", End trial', () => {
  const now = 1000;
  assert.equal(trialCountdown(now + 80 * 60, now), '1 h 20 m');
  assert.equal(trialCountdown(now + 45 * 60, now), '45 m');
  assert.equal(trialCountdown(now + 2 * 3600, now), '2 h');
  assert.equal(trialCountdown(now + 20, now), 'under a minute');
  assert.equal(trialCountdown(now - 5, now), 'under a minute');
  const trial = { model: 'q38', from: 'gemma', hours: 2, startedAt: now - 2400, until: now + 4800 };
  assert.deepEqual(manualTrialBanner(trial, 'q38', label, now), {
    title: 'Trying Qwen 3.8 27B · back to Gemma 4 26B in 1 h 20 m',
    target: 'q38',
    ending: false,
  });
  // Serving something else: no line (the Mac voids the trial on its next tick).
  assert.equal(manualTrialBanner(trial, 'gemma', label, now), null);
  assert.equal(manualTrialBanner(null, 'q38', label, now), null);
  // Its switch still under way, until you end it, and ending.
  assert.equal(
    manualTrialBanner({ ...trial, startedAt: null, until: null }, 'gemma', label, now).title,
    'Switching to Qwen 3.8 27B for a trial · back to Gemma 4 26B after 2 h',
  );
  assert.equal(
    manualTrialBanner({ ...trial, hours: null, until: null }, 'q38', label, now).title,
    'Trying Qwen 3.8 27B until you end it · back to Gemma 4 26B when you do',
  );
  assert.deepEqual(manualTrialBanner({ ...trial, ended: true }, 'q38', label, now), {
    title: 'Ending the trial of Qwen 3.8 27B · back to Gemma 4 26B once the current job finishes',
    target: 'q38',
    ending: true,
  });
  // The views carry it, validated field by field.
  assert.ok(validManualTrial(trial));
  assert.ok(validManualTrial({ model: 'q38' }));
  assert.ok(!validManualTrial({ model: 7 }));
  assert.ok(!validManualTrial({ model: 'q38', until: 'soon' }));
  const state = {
    at: 100,
    controlVersion: 'control-one',
    providerRunning: true,
    actualMode: 'observe',
    hasSavedPlan: true,
    firstPlan: false,
    selected: [],
    demandPolicy: {},
    models: [],
    automatic: { mode: 'manual', phase: 'manual', detail: 'Manual', canEnable: true },
    operation: null,
    lastRequestId: null,
  };
  assert.ok(validOptimizerControl(state));
  assert.ok(validOptimizerControl({ ...state, manualTrial: trial }));
  assert.ok(validOptimizerControl({ ...state, manualTrial: null }));
  assert.ok(!validOptimizerControl({ ...state, manualTrial: { model: 7 } }));
  // The card: the line with End trial, through the same end-trial request.
  const card = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    card,
    /manualTrialBanner\(state\?\.manualTrial, state\?\.currentModel, label, now\)/,
  );
  assert.match(
    card,
    /<strong>\{manualTrial\.title\}<\/strong>[\s\S]*?onClick=\{endTrial\}\s*>\s*End trial/,
  );
  assert.deepEqual(endTrialRequest('id-1'), { action: 'end-trial', requestId: 'id-1' });
  const control = readFileSync(
    new URL('../native/optimizer_control.py', import.meta.url),
    'utf8',
  );
  assert.match(control, /'manualTrial': manual_trial_view\(state\),/);
  assert.match(control, /trial\['ended'\] = True/);
});
