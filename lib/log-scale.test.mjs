import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { logScale, logRows, logTickText, logValueText } from './log-scale.ts';

const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} ≠ ${b}`);

test('a quiet and a busy model both get room; zero stays on the axis at 0', () => {
  // Per warm Mac: a quiet model at 0–0.05, a busy one at 0.6–3.
  const s = logScale([0, 0.004, 0.05, null, 0.6, 3, undefined, NaN]);
  assert.equal(s.constant, 0.001);
  assert.equal(s.toChart(0), 0);
  assert.equal(s.toChart(null), null);
  assert.equal(s.toChart(undefined), null);
  assert.equal(s.toChart(Infinity), null);
  assert.equal(s.toChart('3'), null);
  // The quiet model reaches about half the busy one's height (on a linear axis: 1.7%).
  assert.ok(s.toChart(0.05) / s.toChart(3) > 0.45);
  // Ticks are real values at their real places: 0, then each power of ten past the top.
  assert.deepEqual(
    s.ticks.map((y) => Number(s.fromChart(y).toPrecision(6))),
    [0, 0.01, 0.1, 1, 10],
  );
  // Each step is about as tall as the next, so the chart keeps the 0 label (a tick at 0.001
  // sat so close to 0 that the chart dropped one of the two).
  const steps = s.ticks.slice(1).map((y, i) => y - s.ticks[i]);
  for (const step of steps)
    assert.ok(step / steps[1] > 0.9 && step / steps[1] < 1.15);
  assert.equal(s.top, s.ticks.at(-1));
  assert.ok(s.toChart(3) <= s.top);
  // Every value comes back as itself (tooltips show real values).
  for (const v of [0, 0.004, 0.05, 0.6, 3, 41.5])
    close(s.fromChart(s.toChart(v)), v);
});

test('the log part starts at the smallest reading, never below 0.001', () => {
  assert.equal(logScale([0, 0.3, 80]).constant, 0.1);
  assert.equal(logScale([7, 120]).constant, 1);
  assert.equal(logScale([0.01]).constant, 0.01);
  assert.equal(logScale([0.00002, 1]).constant, 0.001);
  // Requests: 0.3 to 80 gives 0, 1, 10, 100 (0.3 sits between 0 and 1).
  const requests = logScale([0, 0.3, 80]);
  assert.deepEqual(
    requests.ticks.map((y) => Number(requests.fromChart(y).toPrecision(6))),
    [0, 1, 10, 100],
  );
  assert.ok(
    requests.toChart(0.3) > 0 && requests.toChart(0.3) < requests.ticks[1],
  );
});

test('no readings, or only zeros: a 0–10 axis with the lines on 0', () => {
  for (const values of [[], [0, 0], [null, NaN]]) {
    const s = logScale(values);
    assert.equal(s.constant, 1);
    assert.deepEqual(
      s.ticks.map((y) => Number(s.fromChart(y).toPrecision(6))),
      [0, 10],
    );
  }
  // A top value exactly on a power of ten needs no extra tick.
  const s = logScale([0.1, 10]);
  assert.deepEqual(
    s.ticks.map((y) => Number(s.fromChart(y).toPrecision(6))),
    [0, 1, 10],
  );
});

test('chart rows: series keys move to the log scale, the rest and the input are untouched', () => {
  const rows = [
    { at: 1, model0: 0, model1: 2 },
    { at: 2, model0: null, model1: 20 },
  ];
  const copy = structuredClone(rows);
  const s = logScale([0, 2, 20]);
  const out = logRows(rows, ['model0', 'model1', 'missing'], s);
  assert.deepEqual(rows, copy);
  assert.equal(out[0].at, 1);
  assert.equal(out[0].model0, 0);
  assert.equal(out[1].model0, null);
  close(out[1].model1, s.toChart(20));
  assert.ok(!('missing' in out[0]));
});

test('labels: honest axis numbers, tooltips keep small readings readable', () => {
  assert.equal(logTickText(0), '0');
  assert.equal(logTickText(0.001), '0.001');
  assert.equal(logTickText(0.1), '0.1');
  assert.equal(logTickText(1), '1');
  assert.equal(logTickText(1000), '1,000');
  // The chart's own precision, but a reading below it isn't shown as 0.
  assert.equal(logValueText(12.4, 0), '12');
  assert.equal(logValueText(0.3, 0), '0.3');
  assert.equal(logValueText(0.37000000000000016, 2), '0.37');
  assert.equal(logValueText(0.0041, 2), '0.0041');
  assert.equal(logValueText(0, 2), '0');
});

test('TimeChart on a log scale: tooltips and ticks show real values', () => {
  // Overview's Model demand chart had the Log scale switch; it left Overview (Oct 30 pass).
  const shared = readFileSync(
    new URL('../components/dashboard/shared.tsx', import.meta.url),
    'utf8',
  );
  // Tooltips show the real reading, not its place on the log axis.
  assert.match(
    shared,
    /logValueText\(scale\.fromChart\(Number\(v\)\), precision\)/,
  );
  assert.match(shared, /ticks=\{scale\.ticks\}/);
});
