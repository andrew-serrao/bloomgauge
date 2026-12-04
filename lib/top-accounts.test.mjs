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
const { TOP_SHOWN, countText, earnedText, filterAccounts, readLeaderboard } =
  await import('./top-accounts.ts');

// What GET /api/public-leaderboard answers (native/public_leaderboard.py snapshot), shortened.
const answer = (over = {}) => ({
  status: 'ok',
  at: 1792237600,
  updatedAt: 1792237547,
  error: null,
  entries: [
    {
      rank: 2,
      name: 'globular-deer-2789',
      earned: 18.428036,
      tokens: 444632608,
      jobs: 130517,
    },
    {
      rank: 1,
      name: 'meteoric-rabbit-2286',
      earned: 41.285915,
      tokens: 813738786,
      jobs: 327530,
    },
  ],
  ...over,
});

test('reads the answer, best rank first', () => {
  const got = readLeaderboard(answer());
  assert.deepEqual(
    got.entries.map((e) => e.rank),
    [1, 2],
  );
  assert.equal(got.status, 'ok');
  assert.equal(got.updatedAt, 1792237547);
});

test('a row that is not a row is left out, never read as 0', () => {
  const got = readLeaderboard(
    answer({
      entries: [
        null,
        { rank: 1, name: '', earned: 1 },
        { rank: 2, name: 'a', earned: -1 },
        { rank: 3, name: 'b', earned: '5' },
        { rank: 4, name: 'c', earned: 2, tokens: 'x', jobs: -3 },
      ],
    }),
  );
  assert.deepEqual(got.entries, [
    { rank: 4, name: 'c', earned: 2, tokens: null, jobs: null },
  ]);
});

test('an answer that is not ours is null', () => {
  for (const v of [
    null,
    [],
    {},
    answer({ status: 'fine' }),
    answer({ entries: 'x' }),
    answer({ at: 'now' }),
  ])
    assert.equal(readLeaderboard(v), null);
});

test('a missing answer is still readable, with no rows and no time', () => {
  const got = readLeaderboard({
    status: 'missing',
    at: 5,
    entries: [],
    error: 'HTTP 503',
  });
  assert.deepEqual(
    [got.status, got.entries.length, got.updatedAt],
    ['missing', 0, null],
  );
});

test('the filter matches any part of a pseudonym in any case; blank keeps all', () => {
  const { entries } = readLeaderboard(answer());
  assert.deepEqual(
    filterAccounts(entries, ' RABBIT ').map((e) => e.rank),
    [1],
  );
  assert.equal(filterAccounts(entries, '').length, 2);
  assert.equal(filterAccounts(entries, '  ').length, 2);
  assert.equal(filterAccounts(entries, 'zzz').length, 0);
});

test('money shows cents from $10 and a tenth of a cent below', () => {
  assert.equal(earnedText(41.285915), '$41.29');
  assert.equal(earnedText(1234.5), '$1,234.50');
  assert.equal(earnedText(0.5), '$0.50');
  assert.equal(earnedText(0.0042), '$0.004');
  assert.equal(earnedText(0), '$0.000');
});

test('counts are short and a missing one is a dash', () => {
  assert.equal(countText(813738786), '814M');
  assert.equal(countText(1_250_000_000), '1.3B');
  assert.equal(countText(12_300_000_000), '12B');
  assert.equal(countText(2_400_000), '2.4M');
  assert.equal(countText(45_678), '46k');
  assert.equal(countText(999), '999');
  assert.equal(countText(null), '–');
  assert.equal(TOP_SHOWN, 10);
});
