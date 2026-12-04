import test from 'node:test';
import assert from 'node:assert/strict';
import { worthRunning } from './worth-running.ts';

const H = 3600;
const energy = (comparison, rate = 0.18) => ({
  tariff: { id: 1, at: 0, rate, label: '' },
  comparison: { afterCostUsd: null, ...comparison },
});

test('M5 Pro example: 1¢/h jobs, 2.15¢/h base, 17 W at 18¢/kWh is a yes', () => {
  // 24 h: $0.24 jobs, $0.516 base, 0.408 kWh × $0.18 = $0.07344
  const w = worthRunning(
    energy({
      seconds: 24 * H,
      inferenceUsd: 0.24,
      accountBaseUsd: 0.516,
      costUsd: 0.07344,
    }),
  );
  assert.equal(w.state, 'yes');
  assert.ok(Math.abs(w.jobCph - 1) < 1e-9);
  assert.ok(Math.abs(w.baseCph - 2.15) < 1e-9);
  assert.ok(Math.abs(w.powerCph - 0.306) < 1e-9);
  assert.ok(Math.abs(w.watts - 17) < 1e-9);
  assert.ok(Math.abs(w.breakEvenCents - 58.82) < 0.01);
  assert.ok(Math.abs(w.monthlyUsd - 20.48) < 0.01);
});

test('jobs below power but base covers it: only with base reward', () => {
  const w = worthRunning(
    energy({
      seconds: 10 * H,
      inferenceUsd: 0.001,
      accountBaseUsd: 0.215,
      costUsd: 0.01,
    }),
  );
  assert.equal(w.state, 'base-only');
});

test('power above jobs and base: no', () => {
  const w = worthRunning(
    energy({
      seconds: 2 * H,
      inferenceUsd: 0,
      accountBaseUsd: 0,
      costUsd: 0.02,
    }),
  );
  assert.equal(w.state, 'no');
});

test('no rate set: asks for one, never assumes a default', () => {
  const w = worthRunning(
    energy(
      { seconds: 0, inferenceUsd: 0, accountBaseUsd: 0, costUsd: 0 },
      null,
    ),
  );
  assert.equal(w.state, 'no-rate');
  assert.equal(w.netCph, null);
});

test('under one matched hour: warming, no verdict', () => {
  const w = worthRunning(
    energy({
      seconds: 3599,
      inferenceUsd: 1,
      accountBaseUsd: 1,
      costUsd: 0.001,
    }),
  );
  assert.equal(w.state, 'warming');
  assert.equal(w.rateCents, 18);
});

test('zero power cost leaves break-even unknown, not infinite', () => {
  const w = worthRunning(
    energy({
      seconds: 2 * H,
      inferenceUsd: 0.02,
      accountBaseUsd: 0,
      costUsd: 0,
    }),
  );
  assert.equal(w.breakEvenCents, null);
  assert.equal(w.state, 'yes');
});
