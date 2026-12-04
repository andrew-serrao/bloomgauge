import test from 'node:test';
import assert from 'node:assert/strict';

const { rangePlan, rangeTickText } = await import('./pay-ranges.ts');

const band = (low, mid, high, rough = false) => ({ low, mid, high, rough });

test('the axis reaches the highest band and every bar is a share of it', () => {
  const plan = rangePlan([
    { id: 'a', band: band(10, 14.6, 24) },
    { id: 'b', band: band(0.6, 1, 2.2) },
  ]);
  assert.deepEqual(plan.ticks, [0, 10, 20, 30]);
  assert.equal(plan.max, 30);
  assert.deepEqual(
    plan.rows.map((r) => r.id),
    ['a', 'b'],
  );
  assert.equal(plan.rows[0].low, 10 / 30);
  assert.equal(plan.rows[0].mid, 14.6 / 30);
  assert.equal(plan.rows[0].high, 24 / 30);
  assert.ok(
    plan.rows.every((r) => r.low <= r.mid && r.mid <= r.high && r.high <= 1),
  );
});

test('a quiet day still fills the width: the axis never drops under half a cent', () => {
  const plan = rangePlan([{ id: 'a', band: band(0.01, 0.02, 0.05) }]);
  assert.ok(plan.max >= 0.5);
  assert.ok(plan.rows[0].high < 0.2);
});

test('rough bars say so; a band that cannot be drawn is left out, never drawn as zero', () => {
  const plan = rangePlan([
    { id: 'a', band: band(1, 2, 3, true) },
    { id: 'b', band: null },
    { id: 'c', band: band(Number.NaN, 1, 2) },
    { id: 'd', band: band(3, 2, 4) },
    { id: 'e', band: band(-1, 0, 1) },
  ]);
  assert.deepEqual(
    plan.rows.map((r) => [r.id, r.rough]),
    [['a', true]],
  );
  assert.deepEqual(rangePlan([]).rows, []);
});

test('the ranges keep the order they come in: a row is where its rank is, not where its pay is', () => {
  const plan = rangePlan([
    { id: 'low', band: band(0.2, 0.4, 0.8) },
    { id: 'high', band: band(10, 15, 24) },
  ]);
  assert.deepEqual(
    plan.rows.map((r) => r.id),
    ['low', 'high'],
  );
});

test('tick labels: zero bare, cents with the unit, no trailing zeros', () => {
  assert.equal(rangeTickText(0), '0');
  assert.equal(rangeTickText(5), '5¢');
  assert.equal(rangeTickText(0.25), '0.25¢');
  assert.equal(rangeTickText(2.5), '2.5¢');
});
