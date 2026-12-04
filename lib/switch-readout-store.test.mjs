// The shared switch readout reading (1.61 G1): one poll for the card, the strip and the
// header, asked for only while a screen shows it; a missing, malformed or old reading reads
// as no readout.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test, { after } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});
const store = await import('./switch-readout-store.ts');
const { LIVE_POLL_MS, PACE_MS, STALE_AFTER_MS, pollInterval, readingIsStale } =
  store;

const golden = JSON.parse(
  fs.readFileSync(
    new URL('../native/switch_readout_golden.json', import.meta.url),
    'utf8',
  ),
);
const snapshots = golden.cases.flatMap((c) =>
  c.phases.flatMap((p) => p.snapshots),
);
const ready = snapshots.find((s) => s.expected.kind === 'ready').expected;
const switching = snapshots.find(
  (s) => s.expected.kind === 'switching',
).expected;

after(() => store.resetSwitchReadout());

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

/** Serve `bodies` in turn from a fake /api/model-control, counting the requests. */
function serve(...bodies) {
  const calls = [];
  globalThis.fetch = async (url) => {
    calls.push(typeof url === 'string' ? url : url.url);
    const body = bodies[Math.min(calls.length - 1, bodies.length - 1)];
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  };
  return calls;
}

test('how often to look: the fastest screen asking, and 2 s while a switch is live', () => {
  assert.equal(pollInterval([], false), null);
  assert.equal(pollInterval([], true), null);
  assert.equal(pollInterval(['header'], false), PACE_MS.header);
  assert.equal(pollInterval(['header', 'strip'], false), PACE_MS.strip);
  assert.equal(pollInterval(['header', 'strip', 'card'], false), PACE_MS.card);
  assert.equal(pollInterval(['header'], true), LIVE_POLL_MS);
  assert.equal(pollInterval(['strip'], true), LIVE_POLL_MS);
  assert.ok(PACE_MS.card <= LIVE_POLL_MS);
  assert.ok(PACE_MS.header > PACE_MS.strip && PACE_MS.strip > PACE_MS.card);
});

test('a reading is trusted for 30 s', () => {
  assert.equal(STALE_AFTER_MS, 30000);
  assert.equal(readingIsStale(1000, 1000 + STALE_AFTER_MS - 1), false);
  assert.equal(readingIsStale(1000, 1000 + STALE_AFTER_MS), true);
});

test('the payload in /api/model-control is read once for every screen that asks', async () => {
  const calls = serve({ switchReadout: ready, warmup: { status: 'ready' } });
  assert.equal(store.currentReadoutReading(), null);
  const releaseCard = store.watchSwitchReadout('card');
  const releaseHeader = store.watchSwitchReadout('header');
  await settle();
  // Two screens asked; one request answered both, and both read the same reading.
  assert.equal(calls.length, 1);
  assert.deepEqual(calls, ['/api/model-control']);
  const reading = store.currentReadoutReading();
  assert.deepEqual(reading.readout, ready);
  assert.ok(Math.abs(reading.receivedAtMs - Date.now()) < 1000);
  releaseCard();
  releaseHeader();
  // Nobody is asking now: no more requests.
  const before = calls.length;
  await new Promise((resolve) => setTimeout(resolve, 60));
  assert.equal(calls.length, before);
});

test('a response without a readout (an older collector) or with a malformed one reads as no readout', async () => {
  serve({ warmup: { status: 'ready' } });
  let release = store.watchSwitchReadout('card');
  await settle();
  assert.equal(store.currentReadoutReading(), null);
  release();

  serve({ switchReadout: { ...switching, kind: 'working' } });
  release = store.watchSwitchReadout('card');
  await settle();
  assert.equal(store.currentReadoutReading(), null);
  release();

  serve({ switchReadout: 'ready' });
  release = store.watchSwitchReadout('card');
  await settle();
  assert.equal(store.currentReadoutReading(), null);
  release();
});

test('a failed request keeps the last reading until it goes stale, and never makes one up', async () => {
  serve({ switchReadout: switching });
  let release = store.watchSwitchReadout('card');
  await settle();
  assert.equal(store.currentReadoutReading().readout.kind, 'switching');
  release();
  globalThis.fetch = async () => new Response('{}', { status: 503 });
  release = store.watchSwitchReadout('card');
  await settle();
  assert.equal(store.currentReadoutReading().readout.kind, 'switching');
  release();
});
