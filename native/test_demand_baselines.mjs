import test from 'node:test';
import assert from 'node:assert/strict';
import {
  validBaselineReport,
  validConditionalBaseline,
} from '../lib/optimizer-response.ts';
const observation = () => ({
  hours: 0,
  days: 0,
  minutes: 0,
  asOf: null,
  usd: 0,
  paidJobs: 0,
  active: null,
  queued: null,
  warm: null,
  load: null,
  pressure: null,
  usdPerHour: null,
  requestsPerMinute: null,
  tokensPerSecond: null,
  busyPercent: null,
});
const baseline = () => ({
  ...observation(),
  scope: 'similar_demand',
  usable: false,
  weight: 1,
  reason: 'No history',
  blocks: 0,
  coverage: 0,
  overlapHours: 0,
  totalHours: 0,
  lower: null,
  upper: null,
  current: null,
});
const report = () => ({
  at: 100,
  from: 0,
  to: 100,
  model: 'a',
  models: [{ id: 'a', hours: 0, overlapHours: 0 }],
  summary: observation(),
  baseline: baseline(),
  periods: [],
  bands: [{ low: 0, high: null, ...observation() }],
  periodSeconds: 1800,
  scope: 'This Mac',
  method: 'Observed',
});
test('unknown demand outcomes remain null and valid', () => {
  assert.equal(validBaselineReport(report()), true);
  assert.equal(validConditionalBaseline(baseline()), true);
});
test('malformed nested metric values do not reach the chart or controls', () => {
  for (const k of [
    'usdPerHour',
    'active',
    'pressure',
    'warm',
    'tokensPerSecond',
  ]) {
    for (const v of [{}, NaN, '0', undefined]) {
      const r = report();
      r.summary[k] = v;
      assert.equal(validBaselineReport(r), false);
      const b = baseline();
      b[k] = v;
      assert.equal(validConditionalBaseline(b), false);
    }
  }
  for (const changed of [
    { current: {} },
    { weight: NaN },
    { usable: 'true' },
    { reason: {} },
    { lower: {} },
  ])
    assert.equal(
      validConditionalBaseline({ ...baseline(), ...changed }),
      false,
    );
});
test('empty, malformed and oversized period containers are rejected', () => {
  for (const changed of [
    { periods: null },
    { models: [{}] },
    { bands: [{ low: 0, high: {} }] },
    { model: {} },
    { periodSeconds: 0 },
    { periods: Array(603).fill({ at: 1, end: 30, ...observation() }) },
  ])
    assert.equal(validBaselineReport({ ...report(), ...changed }), false);
  assert.equal(
    validBaselineReport({
      ...report(),
      periods: [{ at: 1, end: 30, ...observation(), usdPerHour: 0 }],
    }),
    true,
  );
});
test('comparison coverage and forecast qualification validate independently of all-history coverage', () => {
  const b = {
    ...baseline(),
    forecastUsable: true,
    matchingCoverage: 1,
    otherDemandHours: 10,
    otherContextHours: 2,
    unknownDemandHours: 20,
  };
  assert.equal(validConditionalBaseline(b), true);
  for (const change of [
    { forecastUsable: 'yes' },
    { matchingCoverage: NaN },
    { otherDemandHours: {} },
    { otherContextHours: -1 },
    { unknownDemandHours: '0' },
  ])
    assert.equal(validConditionalBaseline({ ...b, ...change }), false);
  // Signed credit adjustments are real historical outcomes, not malformed telemetry.
  assert.equal(
    validConditionalBaseline({
      ...b,
      usd: -0.1,
      usdPerHour: -0.01,
      lower: -0.02,
      upper: 0,
    }),
    true,
  );
});

// Slack, Oct 1: a new install's Demand & earnings looked like missing data.
test('a new install shows what fills the chart in until the history is enough', async () => {
  const { demandHistoryLearning, demandHistoryNote } =
    await import('../lib/demand-baselines.ts');
  const day = 86400,
    now = 30 * day;
  const period = (at) => ({ ...observation(), at, end: at + 1800, hours: 0.5 });
  const thin = (from, periods, repeatable = false) => ({
    ...report(),
    from,
    to: now,
    periods,
    repeatable,
  });
  // Nothing paired yet, or a few periods from the last hours under "All history".
  assert.equal(demandHistoryLearning(thin(0, []), true), true);
  assert.equal(
    demandHistoryLearning(
      thin(0, [period(now - 7200), period(now - 3600)]),
      true,
    ),
    true,
  );
  // A week's range on a Mac that started two hours ago: still learning.
  assert.equal(
    demandHistoryLearning(thin(now - 7 * day, [period(now - 7200)]), true),
    true,
  );
  // Enough: the chart is back.
  assert.equal(
    demandHistoryLearning(thin(0, [period(now - 7200)], true), true),
    false,
  );
  // An established Mac's last 4 hours: short because the range is, so the chart stays.
  assert.equal(
    demandHistoryLearning(
      thin(now - 4 * 3600, [period(now - 4 * 3600), period(now - 3 * 3600)]),
      true,
    ),
    false,
  );
  // A chosen past period, or an older collector without the flag: as before.
  assert.equal(demandHistoryLearning(thin(0, []), false), false);
  assert.equal(
    demandHistoryLearning({ ...thin(0, []), repeatable: undefined }, true),
    false,
  );
  // Why it is empty, what fills it, and when.
  assert.match(demandHistoryNote, /^Not enough history yet\./);
  assert.match(demandHistoryNote, /which BloomGauge records every minute/);
  assert.match(demandHistoryNote, /usually within a day or two\.$/);
  // The flag is optional but must be a boolean.
  assert.equal(validBaselineReport({ ...report(), repeatable: true }), true);
  assert.equal(validBaselineReport({ ...report(), repeatable: 'no' }), false);
  const { readFileSync } = await import('node:fs');
  const panel = readFileSync(
    new URL('../components/dashboard/demand-baselines.tsx', import.meta.url),
    'utf8',
  );
  assert.match(panel, /demandHistoryLearning\(data, range\.end == null\)/);
  assert.match(panel, /\{learning \? \(/);
  assert.match(panel, /\{demandHistoryNote\}/);
});
