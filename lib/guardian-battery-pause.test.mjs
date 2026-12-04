import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BATTERY_LINE,
  PAUSE_CHOICES,
  batteryPauseBusy,
  batteryPauseExplain,
  batteryPauseNote,
  batteryPauseStatus,
  batterySwitchRequest,
  pauseNowRequest,
  readBatteryPause,
  resumeNowRequest,
  shortcutsText,
} from './guardian-battery-pause.ts';

const view = (over = {}) => ({
  enabled: true,
  state: 'ready',
  by: null,
  how: null,
  method: 'hold',
  power: 'ac',
  since: null,
  until: null,
  detail:
    'On. Darkbloom serves while the Mac is plugged in and pauses on battery.',
  blocker: null,
  failure: null,
  last: null,
  canPause: true,
  canResume: false,
  canKeepServing: false,
  servingOnBattery: false,
  folder: '/Users/example/Library/Application Support/Bloom/Shortcuts',
  lastRequestId: null,
  at: 1_790_000_000,
  ...over,
});

test('the card is read from the control status', () => {
  const value = readBatteryPause({ at: 1, batteryPause: view() });
  assert.equal(value?.state, 'ready');
  assert.equal(value?.method, 'hold');
  const paused = readBatteryPause({
    batteryPause: view({
      state: 'paused',
      by: 'battery',
      how: 'stop',
      method: 'stop',
      power: 'battery',
      since: 1_789_999_000,
      last: {
        at: 1_789_000_000,
        what: 'resumed',
        ok: true,
        detail: 'Resumed.',
      },
    }),
  });
  assert.equal(paused?.how, 'stop');
  assert.equal(paused?.last?.what, 'resumed');
});

test('no Guardian, or a reply that does not fit, hides the card', () => {
  assert.equal(readBatteryPause({ at: 1 }), null); // public build: no batteryPause
  assert.equal(readBatteryPause(null), null);
  assert.equal(readBatteryPause({ batteryPause: [] }), null);
  for (const over of [
    { state: 'maybe' },
    { enabled: 'yes' },
    { by: 'phone' },
    { how: 'hold-ish' },
    { method: 3 },
    { power: 'usb' },
    { since: 'now' },
    { until: Number.NaN },
    { detail: '' },
    { detail: 'x'.repeat(601) },
    { blocker: 5 },
    { failure: {} },
    { last: { at: 1, what: 'x', ok: 'yes', detail: '' } },
    { last: { at: Number.NaN, what: 'x', ok: true, detail: '' } },
    { canPause: null },
    { canResume: 1 },
    { canKeepServing: 'no' },
    { servingOnBattery: undefined },
    { folder: 9 },
    { lastRequestId: 'x'.repeat(65) },
    { at: Number.NaN },
  ])
    assert.equal(
      readBatteryPause({ batteryPause: view(over) }),
      null,
      JSON.stringify(over),
    );
});

test('the status line never only restates the switch', () => {
  assert.equal(batteryPauseStatus(view()), null); // on, on power
  assert.equal(
    batteryPauseStatus(view({ enabled: false, state: 'off', detail: 'Off.' })),
    null,
  );
  const countdown = view({
    power: 'battery',
    detail:
      'On battery. BloomGauge pauses Darkbloom at 3:41 PM unless the Mac is plugged in.',
  });
  assert.match(
    batteryPauseStatus(countdown) ?? '',
    /pauses Darkbloom at 3:41 PM/,
  );
  for (const state of ['waiting', 'pausing', 'paused', 'resuming'])
    assert.equal(
      batteryPauseStatus(view({ state, detail: `State ${state}.` })),
      `State ${state}.`,
    );
  assert.equal(
    batteryPauseStatus(
      view({
        servingOnBattery: true,
        power: 'battery',
        detail: 'Serving on battery.',
      }),
    ),
    'Serving on battery.',
  );
});

test('the note says what failed on the way, and a pause that was given up', () => {
  assert.equal(batteryPauseNote(view()), null);
  // Why a pause cannot start is in the status line, so the note does not say it again.
  assert.equal(
    batteryPauseNote(
      view({
        power: 'battery',
        blocker: 'A Darkbloom add-on is holding the Mac already.',
      }),
    ),
    null,
  );
  assert.equal(
    batteryPauseNote(
      view({ state: 'pausing', failure: 'Darkbloom refused the command.' }),
    ),
    'Darkbloom refused the command.',
  );
  const gaveUp = {
    at: 1,
    what: 'pause',
    ok: false,
    detail:
      'Darkbloom would not stop, so it keeps serving: Error: stop failed.',
  };
  assert.equal(batteryPauseNote(view({ last: gaveUp })), gaveUp.detail);
  assert.equal(
    batteryPauseNote(view({ last: { ...gaveUp, ok: true, what: 'resumed' } })),
    null,
  );
});

test('the explanation follows how this Darkbloom pauses, and names the Shortcuts folder', () => {
  const hold = batteryPauseExplain(view());
  assert.match(hold, /stays connected/);
  assert.doesNotMatch(hold, /Open at Login/);
  const stop = batteryPauseExplain(view({ method: 'stop' }));
  assert.match(stop, /stops Darkbloom/);
  assert.match(stop, /Open at Login/);
  // A pause that stands explains how it was made, not how the next one would be.
  assert.match(
    batteryPauseExplain(view({ method: 'hold', how: 'stop' })),
    /Open at Login/,
  );
  assert.match(
    batteryPauseExplain(view({ method: null })),
    /depends on your Darkbloom version/,
  );
  for (const text of [hold, stop]) assert.match(text, /Bloom\/Shortcuts/);
  assert.equal(shortcutsText(null), '');
  assert.doesNotMatch(
    batteryPauseExplain(view({ folder: null })),
    /Shortcuts:/,
  );
  assert.match(BATTERY_LINE, /battery/);
});

test('polling is faster while a pause is made or ended', () => {
  assert.equal(batteryPauseBusy(view({ state: 'pausing' })), true);
  assert.equal(batteryPauseBusy(view({ state: 'resuming' })), true);
  assert.equal(batteryPauseBusy(view({ state: 'paused' })), false);
  assert.equal(batteryPauseBusy(view()), false);
  assert.equal(batteryPauseBusy(null), false);
});

test('requests carry exactly what the backend accepts', () => {
  assert.deepEqual(batterySwitchRequest(true, 'id'), {
    action: 'battery-pause',
    requestId: 'id',
    enabled: true,
  });
  assert.deepEqual(pauseNowRequest(null, 'id'), {
    action: 'battery-pause',
    requestId: 'id',
    command: 'pause',
  });
  assert.deepEqual(pauseNowRequest(30, 'id'), {
    action: 'battery-pause',
    requestId: 'id',
    command: 'pause',
    minutes: 30,
  });
  assert.deepEqual(resumeNowRequest('id'), {
    action: 'battery-pause',
    requestId: 'id',
    command: 'resume',
  });
  // Pause takes 1 to 1440 minutes, whole numbers only (guardian_pause.MAX_MINUTES).
  for (const choice of PAUSE_CHOICES)
    assert.ok(
      choice.minutes === null ||
        (Number.isInteger(choice.minutes) &&
          choice.minutes >= 1 &&
          choice.minutes <= 24 * 60),
      choice.label,
    );
  assert.equal(PAUSE_CHOICES[0].minutes, null); // until you resume comes first
});
