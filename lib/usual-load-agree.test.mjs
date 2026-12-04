import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});

// 1.61: the Model demand tile's bracket (lib/usual-range.ts) and Analysis > Compare by load's
// "Usual load" row (lib/analysis-compare.ts) are two writings of one rule: the 5th to the 95th
// percentile of a model's last 168 complete hours, from 24 hours up. They must never drift, so
// the two screens show the same numbers for a model.
const { usualRange, readHourlyLoads } = await import('./usual-range.ts');
const { usualLoad } = await import('./analysis-compare.ts');

const REAL = JSON.parse(
  fs.readFileSync(
    new URL('../native/network_view_m5pro_fixture.json', import.meta.url),
    'utf8',
  ),
);

test('the tile bracket and the Usual load row agree on every model of the real file', () => {
  const view = REAL.view;
  const loads = readHourlyLoads(view);
  assert.ok(loads);
  let compared = 0;
  for (const model of view.models) {
    const tile = usualRange(loads, model.id, view.at, null);
    const row = usualLoad(view.start, model.pressure, view.at);
    if (!tile) {
      assert.equal(row, null, model.id);
      continue;
    }
    compared += 1;
    assert.ok(row, model.id);
    assert.deepEqual({ lo: tile.lo, hi: tile.hi, hours: tile.hours }, row);
  }
  assert.ok(compared >= 3, `${compared} models compared`);
});

test('they agree on short, gappy and shifted series, and both give up under 24 hours', () => {
  const end = Math.floor(Date.now() / 3600000) * 3600;
  for (const [hours, gap, shift] of [
    [30, 0, 0],
    [168, 7, 0],
    [200, 5, 3],
    [23, 0, 0],
    [24, 0, 0],
    [40, 2, 1],
  ]) {
    const start = end - hours * 3600;
    const values = Array.from({ length: hours }, (_, i) =>
      gap && i % gap === 0 ? null : ((i * 37 + shift) % 53) / 20,
    );
    const now = end + 600; // ten minutes into the hour in progress
    const tile = usualRange({ start, models: { m: values } }, 'm', now, null);
    const row = usualLoad(start, values, now);
    if (!tile) assert.equal(row, null, `${hours}/${gap}`);
    else
      assert.deepEqual(
        { lo: tile.lo, hi: tile.hi, hours: tile.hours },
        row,
        `${hours}/${gap}`,
      );
  }
});
