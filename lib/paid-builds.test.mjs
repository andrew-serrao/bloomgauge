import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  NOT_IN_LIST,
  notInManagerList,
  paidBuildText,
  readManagerList,
  readPaidBuilds,
} from './paid-builds.ts';
import { modelLabel } from './model-label.ts';

const PLAIN = 'gemma-4-26b';
const QAT = 'gemma-4-26b-qat-4bit';
const QWEN = 'qwen3.5-35b-a3b';

test('reads paidBuilds defensively', () => {
  assert.deepEqual(readPaidBuilds([{ model: PLAIN, paid: QAT }]), [
    { model: PLAIN, paid: QAT },
  ]);
  assert.deepEqual(readPaidBuilds(undefined), []);
  assert.deepEqual(
    readPaidBuilds([{ model: PLAIN }, { model: PLAIN, paid: PLAIN }, null, 3]),
    [],
  );
});

test('reads the Manager list from view=run', () => {
  const list = readManagerList({
    at: 1,
    mode: 'demand',
    selected: [QWEN, PLAIN],
    paidBuilds: [{ model: PLAIN, paid: QAT }],
  });
  assert.deepEqual(list, {
    on: true,
    selected: [QWEN, PLAIN],
    paidBuilds: [{ model: PLAIN, paid: QAT }],
  });
  assert.equal(readManagerList({ at: 1 }), null);
  assert.equal(readManagerList({ mode: 'observe' })?.on, false);
});

test('tags only models outside a saved list while the Manager is on', () => {
  const list = { on: true, selected: [QWEN, PLAIN], paidBuilds: [] };
  assert.equal(notInManagerList(list, QAT), true);
  assert.equal(notInManagerList(list, QWEN), false);
  assert.equal(notInManagerList({ ...list, on: false }, QAT), false);
  assert.equal(notInManagerList({ ...list, selected: [] }, QAT), false);
  assert.equal(notInManagerList(null, QAT), false);
  assert.equal(notInManagerList(list, '@combo:["a","b"]'), false);
  assert.equal(NOT_IN_LIST, 'not in your Manager list');
});

test('the notice names both builds apart and says where to turn it on', () => {
  const { title, text } = paidBuildText({ model: PLAIN, paid: QAT }, modelLabel);
  assert.match(title, /^Turn on Gemma 4 26B .+ for the Manager$/);
  assert.match(text, /Control, Models the Manager uses, Edit/);
  assert.match(text, /paid nothing for this week/);
  console.log(title, '|', text);
});
