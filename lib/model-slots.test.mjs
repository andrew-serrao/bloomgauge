import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  AUTOPILOT_TEXT,
  MODEL_SLOTS_ACTION,
  MODEL_SLOTS_PATH,
  RESET_LABEL,
  RESET_TITLE,
  RESTART_TEXT,
  RESTART_TITLE,
  SLOTS_NOTE,
  SLOTS_PLACE,
  STOPPED_TEXT,
  autopilotText,
  cancelRequest,
  choiceBlocker,
  choiceWarnings,
  confirmLabel,
  confirmText,
  confirmTitle,
  initialChoice,
  readModelSlots,
  restartNeededText,
  restartRequest,
  rotationText,
  showSlots,
  slotsBusy,
  slotsChoices,
  slotsRequest,
  slotsSummary,
  suggestionText,
} from './model-slots.ts';

const read = (relative) =>
  readFileSync(new URL(relative, import.meta.url), 'utf8');
const view = (over = {}) => ({
  available: true,
  mode: 'choose',
  reason: null,
  current: 3,
  configured: true,
  selected: 4,
  min: 2,
  max: 4,
  fit: 4,
  suggested: 4,
  canReset: false,
  restartNeeded: false,
  darkbloom: 'running',
  blocker: null,
  result: null,
  canCancel: false,
  lastRequestId: null,
  remote: false,
  at: 1_790_000_000,
  ...over,
});
const result = (over = {}) => ({
  id: '0f8fad5b-d9cb-469f-a165-70867728950e',
  kind: 'set',
  slots: 4,
  restart: true,
  status: 'done',
  detail: 'Done. Darkbloom restarted and now holds up to 4 models at once.',
  at: 1_790_000_100,
  ...over,
});
const hidden = (over = {}) =>
  view({
    available: false,
    mode: null,
    reason: 'one-model',
    suggested: null,
    ...over,
  });
const autopilot = (over = {}) =>
  view({ mode: 'autopilot', suggested: null, ...over });

test('the view is read strictly; anything else hides the setting', () => {
  for (const good of [
    view(),
    hidden(),
    hidden({ reason: 'all-loaded', selected: 2, max: 2 }),
    autopilot(),
    autopilot({ current: 2, canReset: true }),
    view({ result: result({ status: 'waiting' }), canCancel: true }),
    view({ result: result({ status: 'cancelled', kind: 'restart' }) }),
    view({ restartNeeded: true }),
  ])
    assert.deepEqual(readModelSlots(good), good);
  for (const bad of [
    null,
    [],
    view({ available: 'yes' }),
    view({ mode: 'other' }),
    view({ reason: 'other' }),
    view({ current: 2.5 }),
    view({ max: 33 }),
    view({ min: 1 }), // one slot is never offered
    view({ suggested: 1 }),
    view({ darkbloom: 'busy' }),
    view({ canCancel: 'yes' }),
    view({ restartNeeded: null }),
    view({ result: result({ status: 'gone' }) }),
    view({ result: result({ kind: 'other' }) }),
    view({ at: Number.NaN }),
    // Shown means a mode and a number; choosing needs a range and a suggestion.
    view({ mode: null }),
    hidden({ mode: 'choose' }),
    view({ current: null }),
    view({ suggested: null }),
    view({ max: 1 }),
  ])
    assert.equal(readModelSlots(bad), null, JSON.stringify(bad));
});

test('shown while offered or while a change is applied', () => {
  assert.equal(showSlots(null), false);
  assert.equal(showSlots(view()), true);
  assert.equal(showSlots(autopilot()), true);
  const off = hidden();
  assert.equal(showSlots(off), false);
  for (const status of ['working', 'waiting'])
    assert.equal(showSlots({ ...off, result: result({ status }) }), true);
  assert.equal(showSlots({ ...off, result: result() }), false);
  assert.equal(
    slotsBusy(view({ result: result({ status: 'working' }) })),
    true,
  );
  assert.equal(slotsBusy(view({ result: result() })), false);
});

test('choices run from 2 to the number selected, starting at the suggestion', () => {
  assert.deepEqual(slotsChoices(view()), [2, 3, 4]);
  assert.deepEqual(slotsChoices(view({ selected: 2, max: 2 })), [2]);
  assert.ok(!slotsChoices(view({ selected: 6, max: 6 })).includes(1));
  assert.equal(initialChoice(view()), 4);
  assert.equal(initialChoice(view({ suggested: 2 })), 2);
  assert.equal(initialChoice(view({ suggested: null })), 3);
  assert.equal(initialChoice(view({ suggested: null, current: 9 })), 4);
  assert.equal(initialChoice(view({ suggested: null, current: 1 })), 2);
});

test('plain words for what Darkbloom does now and the suggestion', () => {
  // Short since the Oct 8 copy cut (Andrew: fewer words).
  assert.equal(
    slotsSummary(view()),
    'Up to 3 of your 4 models loaded; the others swap in.',
  );
  assert.equal(
    slotsSummary(view({ selected: 2, max: 2, current: 1 })),
    'Up to 1 of your 2 models loaded; the others swap in.',
  );
  assert.equal(
    slotsSummary(view({ selected: 3, max: 3 })),
    'All 3 of your models stay loaded.',
  );
  assert.equal(suggestionText(view()), 'Suggested: 4 · all 4 fit in memory');
  assert.equal(
    suggestionText(view({ fit: 2, suggested: 2 })),
    'Suggested: 2 · 2 of 4 fit in memory',
  );
  assert.equal(
    suggestionText(view({ fit: 1, suggested: 2 })),
    'Suggested: 2 · too big together for memory',
  );
  assert.equal(
    suggestionText(view({ fit: null, suggested: 3 })),
    'Suggested: 3 · some sizes unknown',
  );
  assert.equal(suggestionText(view({ suggested: null })), '');
});

test('warnings below the number selected and above what fits', () => {
  assert.deepEqual(choiceWarnings(view(), 4), []);
  assert.deepEqual(choiceWarnings(view(), 3), [
    '3 of your 4 models stay loaded at a time, so they take turns; each swap costs a few minutes of warm-up.',
  ]);
  assert.deepEqual(choiceWarnings(view({ fit: 2 }), 4), [
    'Only 2 fit in memory together: with 4, the next one may not load.',
  ]);
  assert.equal(choiceWarnings(view({ fit: 2 }), 3).length, 2);
  assert.deepEqual(choiceWarnings(view({ fit: 1, selected: 2, max: 2 }), 2), [
    'Together they need more memory than this Mac has: the next one may not load.',
  ]);
  assert.deepEqual(choiceWarnings(view({ fit: null }), 4), []); // sizes unknown: no guess
  assert.equal(rotationText(3, 4), choiceWarnings(view(), 3)[0]);
  assert.equal(SLOTS_PLACE, 'Model controls → Models held at once');
});

test('the confirmations say what happens: a restart that lets requests finish, or nothing', () => {
  assert.equal(confirmTitle(4), 'Hold up to 4 models at once?');
  assert.equal(confirmText(view()), RESTART_TEXT);
  assert.equal(
    RESTART_TEXT,
    'Darkbloom restarts to apply this. Requests in progress finish first.',
  );
  assert.equal(confirmLabel(view()), 'Restart Darkbloom');
  assert.equal(confirmText(view({ darkbloom: 'stopped' })), STOPPED_TEXT);
  assert.equal(confirmLabel(view({ darkbloom: 'stopped' })), 'Save');
  assert.equal(RESTART_TITLE, 'Restart Darkbloom now?');
  assert.equal(RESET_TITLE, 'Reset to 3 models at once?');
  assert.equal(RESET_LABEL, 'Reset to 3');
});

test('Autopilot: the number read-only, with no claim that Autopilot picks models', () => {
  assert.equal(
    autopilotText(autopilot({ current: 2 })),
    `Darkbloom holds up to 2 models at once. ${AUTOPILOT_TEXT}`,
  );
  // Autopilot is shadow-only (Oct 8): never say it plans, picks or parks models.
  assert.equal(AUTOPILOT_TEXT, 'Darkbloom Autopilot is on.');
  // Reset to 3 is the normal confirmed change, to 3.
  const id = '0f8fad5b-d9cb-469f-a165-70867728950e';
  assert.deepEqual(slotsRequest(autopilot({ current: 2 }), 3, id), {
    action: 'set',
    requestId: id,
    slots: 3,
    expectedSlots: 2,
    restart: true,
  });
});

test('a number saved but not applied offers Restart, not "already holds"', () => {
  const saved = view({ current: 4, restartNeeded: true });
  assert.equal(choiceBlocker(saved, 4), '');
  assert.equal(
    restartNeededText(saved),
    'Saved: up to 4 models at once · applies after a restart.',
  );
  const id = '0f8fad5b-d9cb-469f-a165-70867728950e';
  assert.deepEqual(restartRequest(saved, id), {
    action: 'restart',
    requestId: id,
    expectedSlots: 4,
  });
  assert.deepEqual(cancelRequest(id), { action: 'cancel', requestId: id });
});

test('the request carries what the person saw', () => {
  const id = '0f8fad5b-d9cb-469f-a165-70867728950e';
  assert.deepEqual(slotsRequest(view(), 4, id), {
    action: 'set',
    requestId: id,
    slots: 4,
    expectedSlots: 3,
    restart: true,
  });
  assert.equal(
    slotsRequest(view({ darkbloom: 'stopped' }), 2, id).restart,
    false,
  );
  assert.equal(MODEL_SLOTS_PATH, '/api/model-slots');
  assert.equal(MODEL_SLOTS_ACTION, 'model-slots');
});

test('the current number or a blocker turns the button off', () => {
  assert.equal(choiceBlocker(view(), 4), '');
  assert.equal(
    choiceBlocker(view(), 3),
    'Darkbloom holds up to 3 models at once now.',
  );
  assert.equal(
    choiceBlocker(view({ blocker: 'Waiting for a fresh reading.' }), 4),
    'Waiting for a fresh reading.',
  );
  assert.equal(
    choiceBlocker(view({ result: result({ status: 'waiting' }) }), 3),
    '',
  );
});

test('the honest note is BK Strategy Lab’s, plain, with no Terminal or command', () => {
  assert.equal(
    SLOTS_NOTE,
    'Holding more models at once usually lowers pay. In recent public data (week to Oct 20), Macs holding two models earned about two thirds as much per hour as Macs running one, and about half as much when Gemma was the main model (BloomGauge’s network data; an independent Eigen Labs test agrees for Gemma). Holding fewer means more swaps, and each swap costs a few minutes of warm-up before the new model earns.',
  );
  for (const words of [
    SLOTS_NOTE,
    RESTART_TEXT,
    STOPPED_TEXT,
    AUTOPILOT_TEXT,
    rotationText(3, 4),
  ]) {
    assert.doesNotMatch(words, /Terminal|\bdarkbloom [a-z]|provider\.toml/);
    assert.doesNotMatch(words, /open source/i);
  }
});

test('the setting sits on Control → Now under the Manager card’s model picker (#controls)', () => {
  const control = read('../components/dashboard/optimizer-control.tsx');
  assert.match(
    control,
    /<div\s+id="controls"\s+className="optimizer-manual-inline"[\s\S]*?<ManualModelControl/,
  );
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  const screen = tab.slice(tab.indexOf('<AppScreen name="now">'));
  assert.ok(screen.indexOf('<OptimizerControl') < screen.indexOf('<ModelSlots />'));
  assert.ok(screen.indexOf('<ModelSlots />') < screen.indexOf('</AppScreen>'));
  const card = read('../components/dashboard/model-slots.tsx');
  assert.match(card, /'X-Bloom-Action': MODEL_SLOTS_ACTION/);
  // Nothing is sent before a confirmation, except Cancel of a waiting change.
  assert.equal(card.match(/void send\(/g)?.length, 2);
  assert.match(card, /void send\(cancelRequest\(result\.id\)\)/);
  assert.match(card, /onClick=\{\(\) => setAsking\(null\)\}/);
});
