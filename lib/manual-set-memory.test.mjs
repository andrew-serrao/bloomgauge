import test from 'node:test';
import assert from 'node:assert/strict';
import {
  activationGB,
  setMemory,
  setMemoryLine,
  setMemoryWarnings,
} from './manual-set-memory.ts';

// Andrew's 48 GB Mac, Oct 13: 31.5 GB free after unloading, reserve 4.8 GB.
const budget = (weights, model = 'x') => ({
  afterUnloadGB: 31.5,
  requiredGB: weights + 4.8 + activationGB(model) + 1,
  reserveGB: 4.8,
});
const NEMOTRON = {
  id: 'nvidia-nemotron-3.5-lightning',
  name: 'Nemotron 3.5',
  memoryGB: 21.3,
  loadBudget: budget(21.3),
};
const NINE = {
  id: 'Qwen3.5-9B',
  name: 'Qwen 3.5 9B',
  memoryGB: 6.8,
  loadBudget: budget(6.8),
};
const GPT = {
  id: 'gpt-oss-20b',
  name: 'GPT-OSS 20B',
  memoryGB: 12,
  loadBudget: budget(12, 'gpt-oss-20b'),
};
const models = [NEMOTRON, NINE, GPT];

test('a model that can never load here is named, with what it needs and what is free', () => {
  const m = setMemory(models, [NEMOTRON.id, NINE.id]);
  assert.equal(Math.round(NEMOTRON.loadBudget.requiredGB * 10) / 10, 32.6);
  assert.deepEqual(setMemoryWarnings(m), [
    'Nemotron 3.5 won’t load on this Mac: needs 32.6 GB, 31.5 GB free.',
  ]);
  // Alone too.
  assert.deepEqual(setMemoryWarnings(setMemory(models, [NEMOTRON.id])), [
    'Nemotron 3.5 won’t load on this Mac: needs 32.6 GB, 31.5 GB free.',
  ]);
});

test('a set adds up as pair_budget: weights each, one reserve, the largest activation, 1 GB each', () => {
  const m = setMemory(models, [NINE.id, GPT.id]);
  // 6.8 + 12 + 4.8 + 5.5 + 2
  assert.equal(Math.round(m.requiredGB * 10) / 10, 31.1);
  assert.equal(m.short, false);
  assert.deepEqual(setMemoryWarnings(m), []);
  assert.equal(setMemoryLine(2, m), '2 chosen · needs 31.1 GB · 31.5 GB free');
  // Each fits alone, the set doesn't.
  const big = { ...GPT, id: 'other', name: 'Other', loadBudget: budget(16) };
  const s = setMemory([NINE, big], [NINE.id, big.id]);
  assert.equal(s.tooBig.length, 0);
  assert.equal(s.short, true);
  assert.deepEqual(setMemoryWarnings(s), [
    'Not enough memory for all of these: they need 35.1 GB, 31.5 GB free. Darkbloom may not load them all.',
  ]);
});

test('one model uses its own budget; no budget falls back to catalog sizes without a warning', () => {
  const one = setMemory(models, [NINE.id]);
  assert.equal(one.requiredGB, NINE.loadBudget.requiredGB);
  assert.deepEqual(setMemoryWarnings(one), []);
  const bare = [
    { id: 'a', name: 'A', memoryGB: 21.3 },
    { id: 'b', name: 'B', memoryGB: 6.8 },
  ];
  const m = setMemory(bare, ['a', 'b']);
  assert.equal(m.budgeted, false);
  assert.deepEqual(setMemoryWarnings(m), []);
  assert.equal(setMemoryLine(2, m), '2 chosen · 28 GB');
  assert.equal(setMemoryLine(0, setMemory(models, [])), '0 chosen');
});
