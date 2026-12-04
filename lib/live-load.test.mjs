// Overview's live CPU, GPU and power graphs (Andrew, Oct 20: option A, under the pulse meter).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { addReading, latestValue, loadReading, LOAD_POINTS } =
  await import('./live-load.ts');

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
const NOW = 1_790_956_355;
const hardware = (at, extra = {}) => ({
  at,
  cpuPercent: 14.2,
  gpuPercent: 81,
  systemWatts: 64.5,
  powerSource: 'AC Power',
  ...extra,
});

test('a reading takes CPU, GPU and watts from the snapshot, nothing when it is stale', () => {
  assert.deepEqual(loadReading(hardware(NOW - 1), NOW, true), {
    at: NOW - 1,
    cpu: 14.2,
    gpu: 81,
    watts: 64.5,
  });
  // Not connected: the time stays, the values go, so the graph shows a gap, not old numbers.
  assert.deepEqual(loadReading(hardware(NOW - 1), NOW, false), {
    at: NOW - 1,
    cpu: null,
    gpu: null,
    watts: null,
  });
  // Watts older than the live limit are not live.
  assert.equal(loadReading(hardware(NOW - 30), NOW, true).watts, null);
  assert.equal(
    loadReading(hardware(NOW, { cpuPercent: 140 }), NOW, true).cpu,
    100,
  );
  assert.equal(loadReading(null, NOW, true), null);
  // No time on the block: the snapshot's time.
  assert.equal(loadReading({ cpuPercent: 3 }, NOW, true).at, NOW);
  assert.equal(loadReading({ systemWatts: 40 }, NOW, true).watts, 40);
  assert.equal(loadReading({ cpuPercent: 3 }, null, true), null);
});

test('readings: once per hardware time, in order, the last two minutes kept', () => {
  let r = [];
  for (let i = 0; i < LOAD_POINTS + 30; i++)
    r = addReading(r, loadReading(hardware(NOW + i), NOW + i, true));
  assert.equal(r.length, LOAD_POINTS);
  assert.equal(r[r.length - 1].at, NOW + LOAD_POINTS + 29);
  // The same snapshot polled again, or an older one, adds nothing.
  assert.equal(
    addReading(r, loadReading(hardware(NOW + 5), NOW + 5, true)).length,
    LOAD_POINTS,
  );
  assert.equal(addReading(r, null).length, LOAD_POINTS);
  assert.equal(latestValue(r, 'watts'), 64.5);
  assert.equal(latestValue([], 'cpu'), null);
});

test('placement: right under the pulse meter, the pulse itself unchanged', () => {
  const page = read('../app/page.tsx');
  const pulse = page.slice(page.indexOf("case 'pulse':"));
  assert.match(
    pulse,
    /<EarningsPulse[\s\S]*?\/>\s*(\{\/\*[\s\S]*?\*\/\}\s*)?<LiveLoad\s+hardware=\{h\}\s+snapshotAt=\{data\?\.at\}/,
  );
  assert.doesNotMatch(
    read('../components/dashboard/earnings-pulse.tsx'),
    /LiveLoad|live-load/,
  );
  // One overlaid graph in the Hardware card's colours: CPU purple, GPU blue, power gold.
  const css = read('../components/dashboard/live-load.css');
  assert.match(css, /--load-cpu: var\(--c-a995ff\);/);
  assert.match(css, /--load-gpu: var\(--c-87b9ff\);/);
  assert.match(css, /--load-watts: var\(--c-f3c57e\);/);
  const tsx = read('../components/dashboard/live-load.tsx');
  assert.equal(tsx.match(/<LoadGraph /g)?.length, 1);
});
