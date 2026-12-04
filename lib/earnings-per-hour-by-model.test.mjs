import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
const loader = registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './cumulative-earnings' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  ALL_EARNINGS,
  BY_MODEL_METRICS,
  UNATTRIBUTED,
  canBreakDownByModel,
  earningsMetrics,
  filterEarningsHours,
  hourlyRateRows,
  modelColor,
  modelEarnings,
  modelRateState,
  periodRate,
} = await import('./model-earnings.ts');
loader.deregister();
const { modelLabel } = await import('./model-label.ts');
const read = (relative) =>
  fs.readFileSync(new URL(relative, import.meta.url), 'utf8');

const HOUR = 1_790_564_400;
const close = (actual, expected, message) =>
  assert.ok(
    Math.abs(actual - expected) < 1e-9,
    `${message ?? ''} expected ${expected}, got ${actual}`,
  );
const hour = (offset, categories, usd) => ({
  at: HOUR + offset * 3600,
  usd: usd ?? Object.values(categories).reduce((a, b) => a + b, 0),
  jobs: 1,
  categories,
});
// The Charts tab's pipeline: tracked hours, the By model series, the rate rows.
function chart(input, observedAt, coverageStartedAt = HOUR, gaps = [], lost) {
  const hours = earningsMetrics(
    input,
    observedAt,
    coverageStartedAt,
    gaps,
    lost,
  );
  const perModel = modelEarnings(hours, observedAt, coverageStartedAt);
  const rows = hourlyRateRows(hours, perModel.series);
  const key = (model) => perModel.series.find((s) => s.model === model)?.key;
  const rate = (row, model) => row.byModel[key(model)];
  return { hours, perModel, rows, key, rate };
}
const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';

test('each model’s $ / hr adds up to the combined Earnings per hour, base rewards and adjustments as their own series', () => {
  const input = [
    hour(0, { [GEMMA]: 0.6, [QWEN]: 0.3, base_reward: 0.1 }),
    // 0.05 has no model label: it stays Unattributed / adjustments.
    hour(1, { [GEMMA]: 0.5, base_reward: 0.05 }, 0.6),
    // The current hour, 20 minutes in: rates use the observed 20 minutes.
    hour(2, { [QWEN]: 0.1, base_reward: 0.01 }),
  ];
  const { rows, perModel, rate } = chart(input, HOUR + 2 * 3600 + 1200);
  assert.deepEqual(
    rows.map((r) => r.at),
    [HOUR, HOUR + 3600, HOUR + 7200],
  );
  close(rate(rows[0], GEMMA), 0.6);
  close(rate(rows[0], QWEN), 0.3);
  close(rate(rows[0], 'base_reward'), 0.1);
  close(rate(rows[1], UNATTRIBUTED), 0.05);
  close(rate(rows[1], 'base_reward'), 0.05);
  close(rate(rows[2], QWEN), 0.3, 'partial hour: $0.10 in 20 min');
  close(rate(rows[2], 'base_reward'), 0.03);
  for (const row of rows) {
    const parts = Object.values(row.byModel).filter((v) => v != null);
    close(
      parts.reduce((a, b) => a + b, 0),
      row.perHour,
      'stack top = combined line',
    );
  }
  // Same series (keys, colors, labels) as the Earnings By model bars.
  assert.deepEqual(
    perModel.series.map((s) => s.key).sort(),
    Object.keys(rows[0].byModel).sort(),
  );
  for (const s of perModel.series) assert.equal(s.color, modelColor(s.model));
  assert.equal(modelLabel(GEMMA), 'Gemma 4 26B');
});

test('an hour where a model recorded nothing is blank, not $0; a recorded $0 or negative adjustment stays', () => {
  const input = [
    hour(0, { [GEMMA]: 0.4 }),
    hour(1, { [QWEN]: 0.2 }),
    hour(2, { [GEMMA]: 0 }),
    hour(3, { [GEMMA]: 0.3, [QWEN]: -0.1 }),
  ];
  const { rows, rate } = chart(input, HOUR + 4 * 3600);
  assert.deepEqual(
    rows.map((r) => [rate(r, GEMMA), rate(r, QWEN)]),
    [
      [0.4, null],
      [null, 0.2],
      [0, null],
      [0.3, -0.1],
    ],
  );
  for (const row of rows)
    for (const v of Object.values(row.byModel))
      assert.ok(v === null || Number.isFinite(v));
});

test('hours with no tracked time or a coverage gap are blank for every model, never divided by zero', () => {
  const input = [
    hour(0, { [GEMMA]: 0.4, base_reward: 0.1 }),
    hour(1, { [GEMMA]: 0.5 }),
    hour(2, { [QWEN]: 0.2 }),
  ];
  // History began when hour 1 ended: hour 0 and hour 1 have no tracked time.
  const late = chart(input, HOUR + 3 * 3600, HOUR + 2 * 3600);
  assert.deepEqual(
    late.rows.map((r) => r.perHour),
    [null, null, 0.2],
  );
  for (const row of late.rows.slice(0, 2))
    assert.ok(Object.values(row.byModel).every((v) => v === null));
  // The money still counts toward the period; only the rate is unknown.
  close(late.perModel.series.find((s) => s.model === GEMMA).usd, 0.9);
  // A coverage gap inside hour 1, or gaps that cannot be placed.
  const gap = chart(input, HOUR + 3 * 3600, HOUR, [
    { start: HOUR + 3700, end: HOUR + 3800 },
  ]);
  assert.ok(Object.values(gap.rows[1].byModel).every((v) => v === null));
  close(gap.rate(gap.rows[0], GEMMA), 0.4);
  const lost = chart(input, HOUR + 3 * 3600, HOUR, [], true);
  for (const row of lost.rows)
    assert.ok(Object.values(row.byModel).every((v) => v === null));
  // A forecast-only placeholder row (no tracked time) cannot divide by zero.
  const [placeholder] = hourlyRateRows(
    [{ at: HOUR, usd: 0.01, categories: { a: 0.01 }, seconds: 0, perHour: 0 }],
    [{ model: 'a', key: 'model_0' }],
  );
  assert.deepEqual(placeholder.byModel, { model_0: null });
});

test('missing hourly records get a blank row, so neither the line nor the bars bridge them', () => {
  const input = [hour(0, { [GEMMA]: 0.4 }), hour(3, { [GEMMA]: 0.3 })];
  const { rows, hours, rate } = chart(input, HOUR + 4 * 3600);
  assert.deepEqual(
    rows.map((r) => [r.at, r.perHour]),
    [
      [HOUR, 0.4],
      [HOUR + 3600, null],
      [HOUR + 3 * 3600, 0.3],
    ],
  );
  assert.equal(rate(rows[1], GEMMA), null);
  // The combined line keeps exactly its earlier rows.
  const before = hours.flatMap((h, i) => {
    const previous = hours[i - 1];
    const point = { at: h.at, perHour: h.perHour };
    return previous && h.at > previous.at + 3600
      ? [{ at: previous.at + 3600, perHour: null }, point]
      : [point];
  });
  assert.deepEqual(
    rows.map(({ at, perHour }) => ({ at, perHour })),
    before,
  );
  assert.deepEqual(hourlyRateRows([], []), []);
});

test('a mid-hour model switch splits the hour by what each model earned, over the same tracked time', () => {
  // Gemma served the first 15 minutes, Qwen the rest; both earned in hour 0.
  // An idle hour (no model loaded) records only what it actually got.
  const input = [
    hour(0, { [GEMMA]: 0.1, [QWEN]: 0.5, base_reward: 0.02 }),
    hour(1, { base_reward: 0.01 }),
    hour(2, {}, 0),
  ];
  const { rows, rate } = chart(input, HOUR + 3 * 3600);
  close(rate(rows[0], GEMMA), 0.1, 'not 0.1 / 0.25 h');
  close(rate(rows[0], QWEN), 0.5);
  close(rows[0].perHour, 0.62);
  assert.deepEqual(
    [rate(rows[1], GEMMA), rate(rows[1], QWEN)],
    [null, null],
  );
  close(rate(rows[1], 'base_reward'), 0.01);
  assert.ok(Object.values(rows[2].byModel).every((v) => v === null));
  assert.equal(rows[2].perHour, 0);
});

test('empty state: no model rate to draw', () => {
  const ready = chart([hour(0, { [GEMMA]: 0.4 })], HOUR + 3600);
  assert.equal(modelRateState(ready.rows, ready.perModel.series), 'ready');
  // Only base rewards, or only older totals without model labels.
  const rewards = chart([hour(0, { base_reward: 0.02 })], HOUR + 3600);
  assert.equal(
    modelRateState(rewards.rows, rewards.perModel.series),
    'noModels',
  );
  const old = chart([hour(0, {}, 0.3)], HOUR + 3600);
  assert.deepEqual(
    old.perModel.series.map((s) => s.model),
    [UNATTRIBUTED],
  );
  assert.equal(modelRateState(old.rows, old.perModel.series), 'noModels');
  // Model earnings, but no hour has a known rate.
  const lost = chart([hour(0, { [GEMMA]: 0.4 })], HOUR + 3600, HOUR, [], true);
  assert.equal(modelRateState(lost.rows, lost.perModel.series), 'noRates');
  assert.equal(modelRateState([], []), 'noRates');

  const charts = read('../components/dashboard/widgets.tsx');
  assert.match(
    charts,
    /hourlyRateChart\.length && rateByModelState === 'ready'/,
  );
  // Redesign pass 2: no Combined choice. A window with only base rewards or older combined
  // totals (noModels) draws the combined rate; one with no model rate says why.
  assert.match(
    charts,
    /const byModel = canBreakDown && perHourByModel !== 'noModels';/,
  );
  assert.doesNotMatch(charts, /Choose Combined total/);
  assert.match(charts, /No per-model rate in this window/);
});

test('period averages per model add up to the headline and match the single-model filter', () => {
  const input = [
    hour(0, { [GEMMA]: 0.6, base_reward: 0.1 }),
    hour(1, { [QWEN]: 0.3, base_reward: 0.1 }),
    hour(2, { [GEMMA]: 0.2 }),
  ];
  const observedAt = HOUR + 2 * 3600 + 1800;
  const { hours, perModel, rows, rate } = chart(input, observedAt);
  const seconds = hours.reduce((a, h) => a + h.seconds, 0);
  assert.equal(seconds, 2.5 * 3600);
  const total = hours.reduce((a, h) => a + h.usd, 0);
  const parts = perModel.series.map((s) => periodRate(s.usd, seconds));
  close(
    parts.reduce((a, b) => a + b, 0),
    periodRate(total, seconds),
  );
  close(
    periodRate(perModel.series.find((s) => s.model === GEMMA).usd, seconds),
    0.32,
  );
  // Filtering to one model counts the same tracked time, other models included.
  const gemma = earningsMetrics(
    filterEarningsHours(input, GEMMA),
    observedAt,
    HOUR,
  );
  close(
    periodRate(
      gemma.reduce((a, h) => a + h.usd, 0),
      gemma.reduce((a, h) => a + h.seconds, 0),
    ),
    0.32,
  );
  rows.forEach((row, i) => {
    if (rate(row, GEMMA) != null) close(rate(row, GEMMA), gemma[i].perHour);
  });
  // A period with a coverage gap or no tracked time has no average.
  assert.equal(periodRate(1, 0), null);
});

test('By model appears for Earnings, Cumulative and Earnings per hour with all models selected, nowhere else', () => {
  assert.deepEqual([...BY_MODEL_METRICS], ['usd', 'cumulative', 'perHour']);
  for (const metric of ['usd', 'cumulative', 'perHour'])
    assert.equal(canBreakDownByModel(metric, ALL_EARNINGS), true, metric);
  for (const metric of ['perMinute', 'perJob', 'other'])
    assert.equal(canBreakDownByModel(metric, ALL_EARNINGS), false, metric);
  for (const model of [GEMMA, 'base_reward', UNATTRIBUTED])
    assert.equal(canBreakDownByModel('perHour', model), false, model);

  const charts = read('../components/dashboard/widgets.tsx');
  // Redesign pass 2 (spec §4): three metrics, always stacked by model when it can be.
  assert.match(
    charts,
    /\{ value: 'usd', label: 'Earnings' \},\s*\{ value: 'cumulative', label: 'Cumulative' \},\s*\{ value: 'perHour', label: 'Per hour' \},\s*\]/,
  );
  assert.match(
    charts,
    /const canBreakDown = canBreakDownByModel\(metric, model\);/,
  );
  assert.match(
    charts,
    /const perHourByModel =\s*canBreakDown && metric === 'perHour'\s*\? modelRateState\(hourlyRateChart, perModel\.series\)\s*: 'ready';/,
  );
  assert.doesNotMatch(charts, /label="Earnings model breakdown"/);
  assert.doesNotMatch(charts, /value: 'perMinute'|value: 'perJob'/);
  // Per hour draws from the shared rate rows; By model stacks them as bars
  // (the branch comes before the combined line) with the same series.
  assert.match(charts, /hourlyRateRows\(hours, perModel\.series\)/);
  assert.match(
    charts,
    /\{byModel \? \(\s*barSeries\.map\(\(s\) => \(\s*<Bar[\s\S]*?dataKey=\{`byModel\.\$\{s\.key\}`\}\s*name=\{modelLabel\(s\.model\)\}[\s\S]*?\) : metric === 'cumulative' \? \([\s\S]*?\) : metric === 'perHour' \? \(\s*<Line/,
  );
  // The unit: rates read in ¢/h like every rate (spec §6), in the tooltip, the headline and
  // the By model list (the legend names the models; the stacked-bar caption was cut in 58).
  assert.match(
    charts,
    /metric === 'perHour' \? centsRate\(Number\(v\)\) : money\(Number\(v\)\)/,
  );
  assert.doesNotMatch(charts, /Each stacked bar/);
  assert.match(
    charts,
    /rateCards\s*\? centsRate\(periodRate\(s\.usd, rateSeconds\)\)/,
  );
  assert.match(charts, /'By model · average per hour'/);
});
