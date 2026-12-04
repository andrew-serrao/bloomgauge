import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  MANAGER_EXPLAIN,
  MANAGER_LINE,
  KEEP_LINE,
  keepEarningLine,
  keepEarningStatus,
  TURN_OFF_QUESTION,
  dayWord,
  keepEarningExplain,
  keepEarningRequest,
  keepEarningSummary,
  lastDetail,
  readKeepEarning,
} from './guardian-keep-earning.ts';

const explain =
  'BloomGauge restarts or reloads your chosen model when Darkbloom stops serving it. It never changes your model choice.';
const view = (over = {}) => ({
  enabled: true,
  scope: 'manual',
  owner: 'you',
  selection: 'gpt-oss-20b',
  autopilot: false,
  keepWarm: true,
  label: 'Keep this Mac earning',
  explain,
  detail: 'Keeping your model gpt-oss-20b running.',
  attention: null,
  last: null,
  canChange: true,
  lastRequestId: null,
  at: 1_790_000_000,
  ...over,
});

test('the setting is read from the control status', () => {
  const value = readKeepEarning({ at: 1, keepEarning: view() });
  assert.equal(value?.scope, 'manual');
  assert.equal(value?.explain, explain);
  const last = {
    at: 1_790_000_000,
    action: 'reload',
    detail:
      'Keep this Mac earning · your model gpt-oss-20b (Manual): Darkbloom unloaded gpt-oss-20b after it sat idle.',
  };
  assert.deepEqual(
    readKeepEarning({ keepEarning: view({ last }) })?.last,
    last,
  );
});

test('builds without Guardian, and replies that do not fit, hide the card', () => {
  assert.equal(readKeepEarning({ at: 1 }), null);
  assert.equal(readKeepEarning(null), null);
  for (const bad of [
    { scope: 'optimizer' },
    { enabled: 'yes' },
    { detail: '' },
    { last: { at: 'now', action: 'reload', detail: 'x' } },
    { at: Number.NaN },
  ])
    assert.equal(readKeepEarning({ keepEarning: view(bad) }), null, bad);
});

test('the summary says who keeps the model running', () => {
  assert.equal(keepEarningSummary(view()), 'On');
  assert.equal(keepEarningSummary(view({ enabled: false })), 'Off');
  assert.equal(
    keepEarningSummary(view({ attention: 'gpt-oss-20b is not ready.' })),
    'Working on it',
  );
  assert.equal(
    keepEarningSummary(view({ scope: 'stopped' })),
    'Darkbloom is off',
  );
  // Only an active Autopilot chooses; no phase (or an unknown one) is just "on".
  assert.equal(
    keepEarningSummary(view({ scope: 'autopilot' })),
    'Autopilot on',
  );
  assert.equal(
    keepEarningSummary(view({ scope: 'autopilot', autopilotPhase: 'active' })),
    'Autopilot manages',
  );
  for (const autopilotPhase of ['shadow', 'waiting', 'paused', 'unknown'])
    assert.notEqual(
      keepEarningSummary(view({ scope: 'autopilot', autopilotPhase })),
      'Autopilot manages',
      autopilotPhase,
    );
  // The detail already says what the Manager does (Review N2).
  assert.equal(keepEarningSummary(view({ scope: 'manager' })), 'Manager on');
});

test('"never changes your model choice" shows only where it is true', () => {
  assert.equal(keepEarningExplain(view()), explain);
  assert.equal(keepEarningExplain(view({ scope: 'autopilot' })), explain);
  // The Manager itself switches models (Review C2).
  const managed = keepEarningExplain(view({ scope: 'manager' }));
  assert.equal(managed, MANAGER_EXPLAIN);
  assert.doesNotMatch(managed, /never changes your model choice/);
  // Shown while the Manager is on: what happens now comes first (UI review, Oct 6).
  assert.match(managed, /^While the Manager is on, /);
  assert.doesNotMatch(managed, /^When the Manager is off/);
  assert.match(managed, /With the Manager off, BloomGauge restarts or reloads the model you chose/);
});

test('58 copy cut: one short line under the Manager, the explanation behind the ⓘ', () => {
  assert.equal(keepEarningLine(view({ scope: 'manager' })), MANAGER_LINE);
  assert.ok(MANAGER_LINE.split(' ').length <= 8);
  // Pass 2: one short line in every mode; the whole rule (view.explain) is behind the ⓘ.
  assert.equal(keepEarningLine(view()), KEEP_LINE);
  assert.ok(KEEP_LINE.split(' ').length <= 8);
  assert.equal(keepEarningExplain(view()), explain);
});

test('pass 2: no status line that only restates the switch', () => {
  assert.equal(keepEarningStatus(view()), null);
  assert.equal(keepEarningStatus(view({ scope: 'manager' })), null);
  assert.equal(
    keepEarningStatus(view({ attention: 'gpt-oss-20b is not ready.' })),
    'Working on it · Keeping your model gpt-oss-20b running.',
  );
  assert.match(
    keepEarningStatus(view({ scope: 'stopped' })),
    /^Darkbloom is off · /,
  );
});

test('a pause on purpose reads "On hold", not "Darkbloom is off"', () => {
  const pause = (paused, detail) =>
    view({ scope: 'stopped', paused, owner: null, detail });
  // Pause on battery and Pause now: the Pause on battery row has the details.
  for (const paused of ['battery', 'user']) {
    const held = pause(paused, 'Paused on battery since 3:13 PM. Long text.');
    assert.equal(keepEarningSummary(held), 'On hold');
    assert.equal(
      keepEarningStatus(held),
      'On hold · Takes over again when the pause ends.',
    );
  }
  // A Darkbloom add-on's hold names the add-on in the server's sentence.
  const addon = pause('addon', 'A Darkbloom add-on (sandbox) holds this Mac.');
  assert.equal(keepEarningSummary(addon), 'On hold');
  assert.equal(
    keepEarningStatus(addon),
    'On hold · A Darkbloom add-on (sandbox) holds this Mac.',
  );
  // Your own Stop and Darkbloom's schedule are still "off".
  for (const paused of [null, undefined])
    assert.equal(
      keepEarningSummary(view({ scope: 'stopped', paused })),
      'Darkbloom is off',
    );
  // Only the stopped scope reads as a hold.
  assert.equal(keepEarningSummary(view({ paused: 'battery' })), 'On');
});

test('the pause field is read when it fits, and ignored when absent (older apps)', () => {
  for (const paused of ['battery', 'user', 'addon', null, undefined])
    assert.ok(
      readKeepEarning({ keepEarning: view({ scope: 'stopped', paused }) }),
      String(paused),
    );
  for (const paused of ['phone', 3, true, ''])
    assert.equal(
      readKeepEarning({ keepEarning: view({ scope: 'stopped', paused }) }),
      null,
      String(paused),
    );
});

test('turning it off is asked first, and says what stops', () => {
  assert.match(TURN_OFF_QUESTION, /^Turn off Keep this Mac earning\?/);
  assert.match(TURN_OFF_QUESTION, /stops reloading or restarting your model/);
});

test('the last action reads without the card title, and says yesterday', () => {
  const last = {
    at: 1_790_000_000,
    action: 'reload',
    detail:
      'Keep this Mac earning · your model gpt-oss-20b (Manual): Darkbloom unloaded it.',
  };
  assert.equal(
    lastDetail(view({ last })),
    'Your model gpt-oss-20b (Manual): Darkbloom unloaded it.',
  );
  assert.equal(
    lastDetail(view({ last: { ...last, detail: 'other text' } })),
    'Other text',
  );
  assert.equal(lastDetail(view()), null);
  const at = (d, h) => new Date(2026, 8, d, h, 30).getTime() / 1000;
  assert.equal(dayWord(at(29, 1), at(29, 23)), '');
  assert.equal(dayWord(at(28, 23), at(29, 1)), 'Yesterday');
});

test('a change is one request with its own ID', () => {
  assert.deepEqual(keepEarningRequest(false, 'id-1'), {
    action: 'keep-earning',
    requestId: 'id-1',
    enabled: false,
  });
});

test('a rotation of Darkbloom’s own models is read, and an odd one hides the card', () => {
  const rotation = { slots: 3, selected: 4 };
  assert.deepEqual(
    readKeepEarning({ keepEarning: view({ rotation }) })?.rotation,
    rotation,
  );
  assert.equal(readKeepEarning({ keepEarning: view() })?.rotation, undefined); // an older app
  assert.equal(
    readKeepEarning({ keepEarning: view({ rotation: null }) })?.rotation,
    null,
  );
  for (const bad of [
    { slots: 4, selected: 4 },
    { slots: 1.5, selected: 4 },
    { slots: 3 },
    'three',
  ])
    assert.equal(readKeepEarning({ keepEarning: view({ rotation: bad }) }), null);
  // The card's words come from the setting's own (lib/model-slots.ts).
  const card = readFileSync(
    new URL('../components/dashboard/guardian-keep-earning.tsx', import.meta.url),
    'utf8',
  );
  assert.match(card, /rotationText\(view\.rotation\.slots, view\.rotation\.selected\)/);
  assert.match(card, /navigation\.navigate\('now#controls'\)/);
});
