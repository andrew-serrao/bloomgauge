import test from 'node:test';
import assert from 'node:assert/strict';
import {
  FORCE_RESTART_ACTION,
  FORCE_RESTART_FAILED,
  FORCE_RESTART_SENT,
  forceRestartAnswer,
  forceRestartRequest,
  readMayBeStuck,
  stuckNotice,
} from './stuck-request.ts';

test('the notice needs a real true from the Mac', () => {
  assert.equal(readMayBeStuck({ basis: 'exact', mayBeStuck: true }), true);
  for (const v of [
    null,
    undefined,
    {},
    { mayBeStuck: false },
    { mayBeStuck: 'true' },
    { mayBeStuck: 1 },
    [],
    'x',
  ])
    assert.equal(readMayBeStuck(v), false);
});

test('the notice says Long request, or Looks stuck once the Mac saw it hang (Oct 24, Oct 25)', () => {
  const run = (extra = {}) => ({
    basis: 'exact',
    since: 100,
    mayBeStuck: true,
    ...extra,
  });
  assert.equal(stuckNotice(null), null);
  assert.equal(stuckNotice(run({ mayBeStuck: false })), null);
  // No request in flight (no basis or start), so nothing, whatever else the flag says.
  assert.equal(stuckNotice({ mayBeStuck: true }), null);
  const long = stuckNotice(run());
  assert.deepEqual([long.kind, long.title], ['long', 'Long request']);
  assert.match(long.text, /cannot tell a very long answer from a loop/);
  assert.doesNotMatch(long.text, /graphics chip/);
  assert.match(
    stuckNotice(run({ gpuPercent: 80 })).text,
    /^The graphics chip is busy \(80%\), so it is still computing\. /,
  );
  const stuck = stuckNotice(run({ stuckFor: 700, gpuPercent: 1 }));
  assert.deepEqual([stuck.kind, stuck.title], ['stuck', 'Looks stuck']);
  assert.match(stuck.text, /looks hung/);
  for (const n of [long, stuck]) assert.doesNotMatch(n.text, /may be stuck/i);
});

test('a Force restart is one action and a request ID, nothing else', () => {
  assert.deepEqual(forceRestartRequest('abc'), {
    action: FORCE_RESTART_ACTION,
    requestId: 'abc',
  });
  assert.equal(FORCE_RESTART_ACTION, 'force-restart-darkbloom');
});

test('the answer says what happened, in the Mac’s own words when it refuses', () => {
  assert.deepEqual(forceRestartAnswer({ restart: { ok: true, forced: true } }), {
    ok: true,
    text: FORCE_RESTART_SENT,
  });
  assert.deepEqual(
    forceRestartAnswer({
      restart: { ok: false, reason: 'Darkbloom is not working on a request right now.' },
    }),
    { ok: false, text: 'Darkbloom is not working on a request right now.' },
  );
  assert.deepEqual(forceRestartAnswer({ error: 'Not allowed.' }), {
    ok: false,
    text: 'Not allowed.',
  });
  for (const v of [null, {}, { restart: {} }, { restart: { ok: false } }])
    assert.deepEqual(forceRestartAnswer(v), {
      ok: false,
      text: FORCE_RESTART_FAILED,
    });
});
