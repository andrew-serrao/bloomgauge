import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const {
  readHourlyLoads,
  weekLoads,
  usualRange,
  busierText,
  USUAL_MIN_HOURS,
  USUAL_WEEK_HOURS,
} = await import('./usual-range.ts');

// The hosted file of Oct 14 22:00 UTC as an M5 Pro 48 GB Mac gets it (/api/network/view): each
// model's mean Load per hour for the last 168 hours, then the hour in progress (null).
const REAL = JSON.parse(
  fs.readFileSync(
    new URL('../native/network_view_m5pro_fixture.json', import.meta.url),
    'utf8',
  ),
);
const NOW = REAL.view.at; // Oct 14 22:10 UTC
const GEMMA = 'gemma-4-26b-qat-4bit';
const GPT = 'gpt-oss-20b';
const QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';
const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const now = (id) => REAL.view.models.find((m) => m.id === id).pressureNow;
const two = (x) => x.toFixed(2);
// A series of `n` hours ending at `end` (UTC seconds, an hour boundary), valued by `at(i)`.
const series = (n, end, at) => ({
  start: end - n * 3600,
  models: { m: Array.from({ length: n }, (_, i) => at(i)) },
});
const HOUR_END = Math.floor(NOW / 3600) * 3600;

test('the network view’s hourly series is read defensively', () => {
  const loads = readHourlyLoads(REAL.view);
  assert.equal(loads.start, REAL.view.start);
  assert.deepEqual(
    Object.keys(loads.models).sort(),
    [QWEN38, 'Qwen3.5-9B', GEMMA, GPT, QWEN36].sort(),
  );
  assert.equal(loads.models[GPT].length, 169);
  assert.equal(loads.models[GPT].at(-1), null);
  for (const odd of [
    null,
    undefined,
    5,
    'x',
    {},
    { start: 'soon', models: [] },
    { start: 1, models: {} },
    { start: 1, models: [] },
    { start: 1, models: [null, 3, { id: 5, pressure: [1] }, { id: 'a' }] },
    { start: Infinity, models: [{ id: 'a', pressure: [1] }] },
  ])
    assert.equal(readHourlyLoads(odd), null, JSON.stringify(odd));
  // A bad hour is a missing hour, not 0.
  const mixed = readHourlyLoads({
    start: 3600,
    models: [{ id: 'a', pressure: [1, 'x', null, -2, NaN, 0, 2.5] }],
  });
  assert.deepEqual(mixed.models.a, [1, null, null, null, null, 0, 2.5]);
});

test('the usual range is the 5th to the 95th percentile hour of the last 168', () => {
  // 168 hours of Load 1..168 in a scrambled order: the 9th lowest and the 159th.
  const end = HOUR_END;
  const order = Array.from({ length: 168 }, (_, i) => ((i * 53) % 168) + 1);
  assert.equal(new Set(order).size, 168);
  const loads = series(168, end, (i) => order[i]);
  const r = usualRange(loads, 'm', end + 600, 80);
  assert.deepEqual([r.lo, r.hi, r.hours], [9, 159, 168]);
  // 9 in 10 of the hours sit between them.
  const inside = order.filter((v) => v >= r.lo && v <= r.hi).length;
  assert.ok(inside / 168 >= 0.89 && inside / 168 <= 0.92, String(inside));
  // The same rule as Compare by load's usual row (lib/analysis-compare.ts usualLoad).
  const week = weekLoads(loads, 'm', end + 600);
  assert.equal(week.length, 168);
  assert.deepEqual(week.slice(0, 3), [1, 2, 3]);
});

test('on the real file: the usual range and where the Load now sits in it', () => {
  const loads = readHourlyLoads(REAL.view);
  const at = (id) => usualRange(loads, id, NOW, now(id));
  const gemma = at(GEMMA);
  assert.deepEqual(
    [two(gemma.lo), two(gemma.hi), gemma.hours],
    ['0.11', '0.62', 168],
  );
  const gpt = at(GPT);
  assert.deepEqual([two(gpt.lo), two(gpt.hi)], ['0.87', '2.17']);
  assert.equal(two(at(QWEN36).hi), '0.24');
  assert.equal(two(at(QWEN38).hi), '0.41');
  // Gemma at 0.489: 19 of the 168 hours were busier (11%).
  assert.equal(Math.round(gemma.busier * 168), 19);
  assert.equal(busierText(gemma.busier), 'busier than this in 11% of hours');
  // Qwen 3.6 at 0.053 is quiet: most hours were busier.
  assert.equal(
    busierText(at(QWEN36).busier),
    'busier than this in 77% of hours',
  );
  // GPT-OSS at 3.05 is above every hour of the week (the busiest hour was 2.54).
  assert.equal(gpt.busier, 0);
  assert.equal(busierText(gpt.busier), 'busiest this week');
  // The hour in progress is left out: a huge reading there changes nothing.
  const odd = readHourlyLoads(REAL.view);
  odd.models[GEMMA][168] = 99;
  assert.deepEqual(usualRange(odd, GEMMA, NOW, 0.4), {
    ...usualRange(loads, GEMMA, NOW, 0.4),
  });
  assert.equal(usualRange(odd, GEMMA, NOW, 0.4).hi, gemma.hi);
});

test('hidden, never 0 or NaN: a short, missing or stale series, or no Load now', () => {
  const end = HOUR_END;
  const flat = (n) => series(n, end, () => 0.5);
  assert.equal(usualRange(flat(USUAL_MIN_HOURS - 1), 'm', end + 60, 0.5), null);
  const day = usualRange(flat(USUAL_MIN_HOURS), 'm', end + 60, 0.5);
  assert.deepEqual([day.lo, day.hi, day.hours], [0.5, 0.5, USUAL_MIN_HOURS]);
  // Hours without a reading do not count.
  const holes = series(168, end, (i) => (i % 2 ? 0.5 : null));
  assert.equal(usualRange(holes, 'm', end + 60, 0.5).hours, 84);
  assert.equal(
    usualRange(
      series(168, end, (i) => (i % 8 ? null : 0.5)),
      'm',
      end + 60,
      0.5,
    ),
    null,
  );
  // No series, another model, nothing to read.
  assert.equal(usualRange(null, 'm', end, 0.5), null);
  assert.equal(usualRange(undefined, 'm', end, 0.5), null);
  assert.equal(usualRange(flat(168), 'other', end, 0.5), null);
  assert.equal(usualRange(flat(168), 'm', Number.NaN, 0.5), null);
  assert.deepEqual(weekLoads(null, 'm', end), []);
  // Hours older than a week do not count: the file stopped updating four days ago.
  const old = series(168, end - 4 * 86400, (i) => i);
  const stale = usualRange(old, 'm', end + 60, 100);
  assert.equal(stale.hours, 168 - 96);
  // …and a file older than six days has under a day left: nothing.
  assert.equal(usualRange(old, 'm', end + 6.5 * 86400, 100), null);
  assert.equal(USUAL_WEEK_HOURS, 168);
  // No Load now: the range stands, the comparison does not.
  const idle = usualRange(flat(168), 'm', end + 60, null);
  assert.equal(idle.busier, null);
  assert.equal(usualRange(flat(168), 'm', end + 60, Number.NaN).busier, null);
  assert.equal(usualRange(flat(168), 'm', end + 60, undefined).busier, null);
  // Never NaN anywhere.
  for (const r of [day, stale, idle])
    for (const v of [r.lo, r.hi, r.hours])
      assert.ok(Number.isFinite(v), JSON.stringify(r));
});

test('"busier than this in X% of hours": never 0%, never 100%, never NaN', () => {
  assert.equal(busierText(0), 'busiest this week');
  assert.equal(busierText(1), 'busier than this in every hour');
  assert.equal(busierText(0.001), 'busier than this in under 1% of hours');
  assert.equal(busierText(0.004), 'busier than this in under 1% of hours');
  assert.equal(busierText(0.005), 'busier than this in 1% of hours');
  assert.equal(busierText(0.5), 'busier than this in 50% of hours');
  assert.equal(busierText(0.62), 'busier than this in 62% of hours');
  assert.equal(busierText(0.996), 'busier than this in 99% of hours');
  for (const odd of [null, undefined, Number.NaN, Infinity, -0.1, 1.5])
    assert.equal(busierText(odd), null, String(odd));
  for (let i = 0; i <= 168; i++) {
    const text = busierText(i / 168);
    assert.doesNotMatch(text, /\b0%|100%|NaN|undefined/, text);
  }
});
