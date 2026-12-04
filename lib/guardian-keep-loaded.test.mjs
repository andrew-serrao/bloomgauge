import test from 'node:test';
import assert from 'node:assert/strict';
import {
  dismissRequest,
  keepLoadedBusy,
  keepLoadedRequest,
  keepLoadedSummary,
  readKeepLoaded,
} from './guardian-keep-loaded.ts';

const reason =
  'Darkbloom pays the base reward only while a model is loaded. Recommended if this Mac mostly earns. The model stays in memory while idle.';
const view = (over = {}) => ({
  enabled: false,
  state: 'off',
  detail:
    'Off. Darkbloom unloads the model after 1 h without requests, its default.',
  reason,
  policy: {
    minutes: 60,
    chosen: false,
    summary: 'Darkbloom unloads the model after 1 h without requests.',
  },
  recommended: false,
  recommendation: null,
  unloads: 0,
  canChange: true,
  lastRequestId: null,
  at: 1_790_000_000,
  ...over,
});

test('the setting is read from the control status', () => {
  const value = readKeepLoaded({ at: 1, keepLoaded: view() });
  assert.equal(value?.state, 'off');
  assert.equal(value?.reason, reason);
  assert.equal(
    readKeepLoaded({ at: 1, keepLoaded: view({ policy: null }) })?.policy,
    null,
  );
});

test('no Guardian, or a reply that does not fit, hides the card', () => {
  assert.equal(readKeepLoaded({ at: 1 }), null); // public build: no keepLoaded
  assert.equal(readKeepLoaded(null), null);
  for (const over of [
    { state: 'maybe' },
    { enabled: 'yes' },
    { detail: '' },
    { detail: 'x'.repeat(601) },
    { policy: { minutes: -1, chosen: false, summary: '' } },
    { policy: { minutes: 1.5, chosen: false, summary: '' } },
    { recommendation: 5 },
    { unloads: -1 },
    { canChange: null },
    { at: Number.NaN },
  ])
    assert.equal(
      readKeepLoaded({ keepLoaded: view(over) }),
      null,
      JSON.stringify(over),
    );
});

test('the title line says where the setting stands', () => {
  assert.equal(keepLoadedSummary(view()), 'Off');
  assert.equal(
    keepLoadedSummary(view({ recommended: true })),
    'Off · recommended',
  );
  assert.equal(
    keepLoadedSummary(view({ state: 'pending' })),
    'On · applies after a restart',
  );
  assert.equal(keepLoadedSummary(view({ state: 'on' })), 'On');
  assert.equal(
    keepLoadedSummary(view({ state: 'restarting' })),
    'Restarting Darkbloom…',
  );
  assert.equal(keepLoadedBusy(view({ state: 'saving' })), true);
  assert.equal(keepLoadedBusy(view({ state: 'on' })), false);
  assert.equal(keepLoadedBusy(null), false);
});

test('requests carry exactly what the backend accepts', () => {
  assert.deepEqual(keepLoadedRequest(true, 'id'), {
    action: 'keep-loaded',
    requestId: 'id',
    enabled: true,
  });
  assert.deepEqual(dismissRequest('id'), {
    action: 'keep-loaded',
    requestId: 'id',
    dismiss: true,
  });
});
