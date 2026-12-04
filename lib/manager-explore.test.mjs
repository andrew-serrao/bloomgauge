import test from 'node:test';
import assert from 'node:assert/strict';
import { readExplore, exploreRequest, exploreTrialLine } from './manager-explore.ts';

test('reads manager.explore from the control poll, or null without it', () => {
  assert.equal(readExplore({}), null);
  assert.equal(readExplore({ manager: { explore: { on: 'yes' } } }), null);
  const v = readExplore({
    manager: { explore: { on: true, nextAt: null, trial: { model: 'c', from: 'b', startedAt: 100 } } },
  });
  assert.equal(v.on, true);
  assert.equal(v.trial.model, 'c');
  assert.equal(v.trial.judgeAt, 100 + 65 * 60);
  assert.equal(v.trial.firstJobBy, 100 + 20 * 60);
});

test('the request and the trial line', () => {
  assert.deepEqual(exploreRequest(false), { action: 'manager-explore', on: false });
  const line = exploreTrialLine({ firstJobBy: 1, judgeAt: 2 }, (s) => `t${s}`);
  assert.equal(line, 'Back sooner if no job by t1 · judged at t2 on your own pay');
});
