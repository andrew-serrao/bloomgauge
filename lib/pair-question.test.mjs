import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pairQuestion } from './mode-confirm.ts';

const name = (id) => ({ g: 'Gemma 4 26B 8-bit', q: 'Qwen 3.6 35B A3B', n: 'Nemotron' })[id] ?? id;
const applied = (serving, running = true) => ({ mode: 'manual', serving, running });
const p = (picks, mode = 'manual') => ({ mode, picks });

test('one model, another mode, or the same set running: no question', () => {
  assert.equal(pairQuestion(applied(['q']), p(['g']), name), null);
  assert.equal(pairQuestion(applied(['q']), p(['g', 'q'], 'manager'), name), null);
  assert.equal(pairQuestion(applied(['q', 'g']), p(['g', 'q']), name), null);
});

test('two models ticked while one serves: asks before the pair', () => {
  const ask = pairQuestion(applied(['q']), p(['q', 'g']), name);
  assert.equal(ask.title, 'Run both models together?');
  assert.match(ask.detail, /Qwen 3\.6 35B A3B \+ Gemma 4 26B 8-bit will run at the same time/);
  assert.match(ask.detail, /untick the others/);
});

test('a stopped Mac with the same set still asks', () => {
  assert.ok(pairQuestion(applied(['q', 'g'], false), p(['q', 'g']), name));
});

test('three models, and a set that will not fit, say so', () => {
  const ask = pairQuestion(applied([]), p(['q', 'g', 'n']), name, {
    requiredGB: 53.9,
    freeGB: 41.4,
    short: true,
  });
  assert.equal(ask.title, 'Run all 3 models together?');
  assert.match(ask.detail, /need about 54 GB and 41 GB is free, so some may not load/);
});
