import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { pulseDemandView } from './earnings-pulse.ts';

// The Pulse's Load line reads the Model demand card's Load (glossary, Andrew Oct 6): requests
// per warm Mac over the last 10 minutes, against the card's usual at this hour.
const now = 1_790_000_000;
const reading = (over = {}) => ({
  at: now - 120,
  load: 1.5,
  usual: 0.5,
  ...over,
});

test('the arc sits on the needle scale at load ÷ usual', () => {
  const view = pulseDemandView(reading(), 4, 1.2, now);
  assert.equal(view.load, 1.5);
  assert.equal(view.ratio, 3);
  assert.equal(view.fraction, 0.75);
  assert.equal(view.hint, null);
  assert.equal(
    pulseDemandView(reading({ load: 10 }), 8, 1, now).fraction,
    1,
  );
  // Andrew's Overview, Oct 6: the card read 0.14 under a usual of 0.28 → 0.5× usual.
  const quiet = pulseDemandView(reading({ load: 0.14, usual: 0.28 }), 4, 1, now);
  assert.ok(Math.abs(quiet.ratio - 0.5) < 1e-9);
});

test('the hint separates routing problems from a quiet network', () => {
  assert.equal(
    pulseDemandView(reading({ load: 0.55 }), 4, 0.2, now).hint,
    'routing',
  );
  assert.equal(
    pulseDemandView(reading({ load: 0.15 }), 4, 0.2, now).hint,
    'low',
  );
  assert.equal(
    pulseDemandView(reading({ load: 0.4 }), 4, 0.2, now).hint,
    'routing',
  );
  assert.equal(
    pulseDemandView(reading({ load: 0.15 }), 4, null, now).hint,
    null,
  );
});

test('without a usual it shows Load only; bad or old readings hide it', () => {
  const early = pulseDemandView(reading({ usual: null }), 4, 1, now);
  assert.equal(early.fraction, null);
  assert.equal(early.ratio, null);
  assert.equal(early.load, 1.5);
  assert.equal(pulseDemandView(reading({ usual: 0 }), 4, 1, now).ratio, null);
  for (const bad of [
    null,
    undefined,
    'x',
    reading({ at: now - 1000 }),
    reading({ load: -1 }),
    reading({ load: Number.NaN }),
    reading({ usual: 'high' }),
  ]) {
    assert.equal(pulseDemandView(bad, 4, 1, now), null);
  }
});

test('one Load on Overview: the Pulse reads the card’s history, worded with the glossary', () => {
  const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8');
  const pulse = read('../components/dashboard/earnings-pulse.tsx');
  const card = read('../components/dashboard/demand-glance.tsx');
  // Same source: both read the shared history hook; the Pulse uses the card's own reading.
  assert.match(card, /useDemandHistory\('24h', 60000, paused\)/);
  assert.match(card, /useDemandHistory\('7d', 30 \* 60000, paused\)/);
  assert.match(
    pulse,
    /modelLoadNow\(loadDay\.data, loadWeek\.data, loadModel, hourly\)/,
  );
  assert.doesNotMatch(pulse, /pulse\?\.demand\b/);
  // "Load 0.14 · 0.5× usual": the card's number format and the glossary's ×usual.
  assert.match(pulse, /`Load \$\{pressureText\(demand\.load\)\}`/);
  assert.match(pulse, /timesUsual\(demand\.ratio\)/);
  assert.doesNotMatch(pulse, /× usual for this time of day|Network demand'/);
});
