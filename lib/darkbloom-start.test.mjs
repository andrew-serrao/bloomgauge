// Start Darkbloom (lib/darkbloom-start.ts): when the app's banner shows, what it sends, and the
// Mac's answer to it.
import assert from 'node:assert/strict';
import test from 'node:test';

const s = await import('./darkbloom-start.ts');

const NOW = 1_800_000_000;
const manual = (provider = {}, over = {}) => ({
  at: NOW - 2,
  session: 's',
  mode: 'manual',
  currentModel: 'gemma',
  models: [],
  switching: false,
  canCancel: false,
  status: 'ok',
  detail: '',
  providerControl: {
    status: 'stopped',
    version: 'pv-1',
    model: 'gemma',
    detail: 'Stopped.',
    canStart: true,
    canStop: false,
    canEnableEndpoint: false,
    ...provider,
  },
  ...over,
});

test('the banner shows only for a fresh reading of a stopped Darkbloom', () => {
  assert.equal(s.darkbloomOff(manual(), NOW), true);
  assert.equal(s.darkbloomOff(manual({ status: 'running' }), NOW), false);
  assert.equal(s.darkbloomOff(manual({ status: 'unavailable' }), NOW), false);
  assert.equal(s.darkbloomOff(manual({ status: 'unknown' }), NOW), false);
  assert.equal(s.darkbloomOff(manual(), NOW + 120), false); // a stale reading
  assert.equal(s.darkbloomOff(null, NOW), false);
});

test("Start is the model controls' provider-start, by the provider's version", () => {
  assert.deepEqual(s.startRequest(manual(), 'id-1'), {
    action: 'provider-start',
    requestId: 'id-1',
    expectedProvider: 'pv-1',
  });
});

test("a Start the Mac can't take says why in its words", () => {
  assert.equal(s.startBlocker(manual()), null);
  assert.equal(
    s.startBlocker(
      manual({ canStart: false, detail: 'Choose a model first.' }),
    ),
    'Choose a model first.',
  );
  assert.match(
    s.startBlocker(manual({ canStart: false, operationPending: true })),
    /current Darkbloom command/,
  );
  assert.match(s.startBlocker(null), /Checking/);
});

test('the answer is read only for our own request', () => {
  const m = manual({
    lastResult: {
      id: 'mine',
      status: 'completed',
      detail: 'Darkbloom started.',
    },
  });
  assert.deepEqual(s.startResult(m, 'mine'), {
    status: 'completed',
    detail: 'Darkbloom started.',
  });
  assert.equal(s.startResult(m, 'other'), null);
  assert.equal(s.startResult(m, null), null);
});

test('a Start stops counting once another command replaced its answer, or none came', () => {
  const answer = (id, status) =>
    manual({ lastResult: { id, status, detail: '', at: NOW } });
  // No Start sent.
  assert.equal(s.startWorking(manual(), null, 0, NOW), false);
  // The Mac is working on ours, however long it takes.
  assert.equal(s.startWorking(answer('mine', 'working'), 'mine', NOW - 600, NOW), true);
  // Ours finished or failed.
  assert.equal(s.startWorking(answer('mine', 'completed'), 'mine', NOW - 5, NOW), false);
  assert.equal(s.startWorking(answer('mine', 'failed'), 'mine', NOW - 5, NOW), false);
  // Just sent, the reading is from before the Mac took it: still starting.
  assert.equal(s.startWorking(manual(), 'mine', NOW - 3, NOW), true);
  assert.equal(s.startWorking(answer('old', 'completed'), 'mine', NOW - 3, NOW), true);
  // A later Stop replaced our answer (days later): the button is a Start again.
  assert.equal(s.startWorking(answer('a-stop', 'completed'), 'mine', NOW - 86400, NOW), false);
  // The Start never reached the Mac: it stops counting after START_ANSWER_SECONDS.
  assert.equal(
    s.startWorking(manual(), 'mine', NOW - s.START_ANSWER_SECONDS, NOW),
    false,
  );
});
