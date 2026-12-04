import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { BUSIEST_SHOWN, directoryRows, matchesDirectory } =
  await import('./provider-directory.ts');

// Rows shaped like /v1/stats providers (shortened).
const mac = (n, chip, model, tokens, extra = {}) => ({
  id: `0000000${n}-aaaa-bbbb`,
  chip,
  current_model: model,
  models: [model],
  trust_level: 'self_signed',
  tokens_generated: tokens,
  ...extra,
});
const fleet = [
  mac(1, 'Apple M4 Max', 'ternary-bonsai-2-27b', 500),
  mac(2, 'Apple M2 Ultra', 'gpt-oss-20b', 900),
  mac(3, 'Apple M4 Max', 'qwen3.6-35b-a3b', 700, {
    models: ['qwen3.6-35b-a3b', 'gpt-oss-20b'],
  }),
  mac(4, 'Apple M1', undefined, undefined, { models: undefined }),
];

test('no search: the busiest 15, or all in the list order on request', () => {
  const many = Array.from({ length: 20 }, (_, i) => mac(i, 'Apple M4', 'm', i));
  const top = directoryRows(many, '', false);
  assert.equal(top.rows.length, BUSIEST_SHOWN);
  assert.equal(top.rows[0].tokens_generated, 19);
  assert.equal(top.searching, false);
  assert.deepEqual(directoryRows(many, '  ', true).rows, many);
});

test('a search covers every Mac, busiest first, even past the first 15', () => {
  const got = directoryRows(fleet, 'm4 max', false);
  assert.deepEqual(
    got.rows.map((r) => r.id.slice(0, 8)),
    ['00000003', '00000001'],
  );
  assert.equal(got.searching, true);
  const many = Array.from({ length: 30 }, (_, i) =>
    mac(i, i === 29 ? 'Apple M9' : 'Apple M4', 'm', i),
  );
  assert.equal(directoryRows(many, 'm9', false).rows.length, 1);
});

test('every word must match; a model any Mac holds counts, not only the current one', () => {
  assert.deepEqual(
    directoryRows(fleet, 'gpt-oss ultra', true).rows.map((r) => r.chip),
    ['Apple M2 Ultra'],
  );
  assert.equal(directoryRows(fleet, 'gpt-oss', true).rows.length, 2);
  assert.equal(directoryRows(fleet, 'nonesuch', true).rows.length, 0);
});

test('a row missing fields is still searchable and never throws', () => {
  assert.equal(matchesDirectory({}, 'x'), false);
  assert.equal(matchesDirectory({}, ''), true);
  assert.equal(matchesDirectory(fleet[3], 'apple m1'), true);
});

test('the id matches by any part, any case', () => {
  assert.equal(directoryRows(fleet, '00000002-AAAA', true).rows.length, 1);
});
