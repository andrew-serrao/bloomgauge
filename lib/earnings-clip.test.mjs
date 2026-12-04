import assert from 'node:assert/strict';
import test from 'node:test';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './cumulative-earnings' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { clipEarningsHours, hourOverlap } = await import('./model-earnings.ts');

const H = 3600;
const hour = (at, usd, extra = {}) => ({
  at,
  usd,
  categories: { m: usd },
  jobs: 10,
  seconds: H,
  ...extra,
});

test('a bucket wholly inside the window is returned as it is', () => {
  const h = hour(0, 1);
  assert.equal(clipEarningsHours([h], -10, 2 * H)[0], h);
});

test('Last 5m at :30 past the hour counts the 5 minutes, not the whole hour', () => {
  // 12:30 now; the 12:00 bucket earned $1 over its 30 observed minutes.
  const now = 12 * H + 1800;
  const h = hour(12 * H, 1, { seconds: 1800 });
  const [c] = clipEarningsHours([h], now - 300, now, now);
  // The hour in progress earned only until now, so the last 5 minutes hold 5/30 of it.
  assert.ok(Math.abs(c.usd - 1 / 6) < 1e-6);
  assert.equal(c.jobs, 2);
  assert.ok(Math.abs(c.seconds - 300) < 1e-9);
});

test('Last 1h at :30 takes half of the finished hour and all of the hour in progress', () => {
  const now = 12 * H + 1800;
  const hours = [hour(11 * H, 2), hour(12 * H, 1, { seconds: 1800 })];
  const out = clipEarningsHours(hours, now - H, now, now);
  assert.ok(Math.abs(out[0].usd - 1) < 1e-6);
  assert.ok(Math.abs(out[1].usd - 1) < 1e-6);
});

test('categories still add up to the money after a cut', () => {
  const h = hour(0, 0.123457, {
    categories: { a: 0.1, b: 0.023457 },
  });
  const [c] = clipEarningsHours([h], H / 3, 2 * H);
  const sum = Object.values(c.categories).reduce((a, b) => a + b, 0);
  assert.ok(Math.abs(sum - c.usd) < 1e-9);
});

test('unknown job counts stay unknown and a bucket outside the window is zero', () => {
  assert.equal(
    clipEarningsHours([hour(0, 1, { jobs: null })], H / 2, 2 * H)[0].jobs,
    null,
  );
  assert.equal(hourOverlap(0, 2 * H, 3 * H), 0);
  assert.equal(clipEarningsHours([hour(0, 1)], 2 * H, 3 * H)[0].usd, 0);
});
