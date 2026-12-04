import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  readServingNow,
  servingBasis,
  servingLine,
  servingTitle,
} from './serving-now.ts';

test('the same words as native/serving_now.py (one table for both)', () => {
  const table = JSON.parse(
    readFileSync(
      new URL('../native/serving_now_words.json', import.meta.url),
      'utf8',
    ),
  );
  assert.ok(table.length >= 6);
  for (const c of table)
    assert.equal(
      servingLine({ basis: c.basis, since: 1000 }, 1000 + c.seconds),
      c.line,
      JSON.stringify(c),
    );
});

test('a 20-minute request: how long, and paid when it finishes', () => {
  const s = readServingNow({
    basis: 'exact',
    since: 1000,
    seconds: 1200,
    model: 'gemma',
    gpuPercent: 96,
    watts: 48.2,
    text: 'ignored',
  });
  assert.deepEqual(s, {
    basis: 'exact',
    since: 1000,
    model: 'gemma',
    gpuPercent: 96,
    watts: 48.2,
  });
  assert.equal(servingTitle(s, 2200), 'Working on a request for 20 min');
  assert.match(servingBasis(s), /pays for a request when it finishes/);
});

test('the GPU proxy says likely, and how busy', () => {
  const s = readServingNow({
    basis: 'proxy',
    since: 0,
    gpuPercent: 88.4,
    watts: 41.6,
  });
  assert.equal(servingTitle(s, 90), 'Likely working on a request now');
  assert.match(servingBasis(s), /graphics chip busy \(88%, 42 W\)/);
});

test('anything else is no reading', () => {
  for (const v of [
    null,
    undefined,
    'working',
    {},
    { basis: 'guess', since: 1 },
    { basis: 'exact' },
    { basis: 'exact', since: Number.NaN },
  ])
    assert.equal(readServingNow(v), null);
});
