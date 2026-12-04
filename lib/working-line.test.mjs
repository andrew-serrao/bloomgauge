import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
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
const { chipSentence, readWorking, switchSide, workingLine } =
  await import('./working-line.ts');

const w = (extra = {}) => ({
  basis: 'exact',
  since: 1000,
  draining: false,
  remaining: null,
  mayBeStuck: false,
  stuckFor: null,
  gpuPercent: null,
  autoForceAt: null,
  ...extra,
});
const name = (id) => id.toUpperCase();
const readout = (kind, restart = 'ok', to = 'gemma') => ({
  kind,
  to,
  stages: [{ id: 'restart', state: restart }],
});

test('nothing without a request in flight', () => {
  assert.equal(workingLine(null, null, 2000), null);
  assert.equal(readWorking({ basis: 'x', since: 1 }), null);
  assert.equal(workingLine({ basis: 'exact' }, null, 2000), null);
});

test('a plain request says how long and that it pays when it finishes', () => {
  assert.deepEqual(workingLine(w(), null, 1030), {
    title: 'Working on a request',
    sub: 'Paid when it finishes',
    short: 'Working',
    stuck: false,
  });
  assert.equal(
    workingLine(w(), null, 1000 + 4 * 60).title,
    'Working on a request · 4 min',
  );
  assert.equal(
    workingLine(w({ basis: 'proxy' }), null, 1000 + 120).title,
    'Likely working on a request · 2 min',
  );
});

test('a drain, or a switch running, says it is finishing the request first', () => {
  const l = workingLine(w({ draining: true, remaining: 1 }), null, 1000 + 240);
  assert.equal(l.title, 'Finishing a request · 4 min');
  assert.equal(l.sub, 'Darkbloom waits for it to finish');
  const s = workingLine(
    w(),
    switchSide(readout('switching'), name),
    1000 + 240,
  );
  assert.equal(s.title, 'Finishing a request · 4 min');
  assert.equal(s.sub, 'Then switching to GEMMA');
  assert.equal(s.short, 'Finishing · 4 min');
  assert.equal(
    workingLine(w({ draining: true, remaining: 2 }), null, 1000).title,
    'Finishing 2 requests',
  );
});

test('a switch held at the restart step waits for the request and tries again', () => {
  const side = switchSide(readout('held', 'held'), name);
  assert.deepEqual(side, { live: false, waits: true, to: 'GEMMA' });
  const l = workingLine(w(), side, 1000 + 11 * 60);
  assert.equal(l.title, 'Working on a request · 11 min');
  assert.equal(l.short, 'Switch waiting · 11 min');
  assert.equal(l.sub, 'Switch to GEMMA waits for it. Tries again when it ends');
  // Held for another reason (the restart limit) is not about the request.
  assert.equal(switchSide(readout('held', 'ok'), name), null);
  assert.equal(switchSide(readout('ready'), name), null);
});

test('the stuck flag follows the request', () => {
  assert.equal(
    workingLine(w({ mayBeStuck: true }), null, 1000 + 800).stuck,
    true,
  );
});

test('the hung-request and chip fields are read strictly, and an older Mac without them still reads (Oct 24)', () => {
  const base = { basis: 'exact', since: 1 };
  assert.deepEqual(
    [
      readWorking(base).stuckFor,
      readWorking(base).gpuPercent,
      readWorking(base).mayBeStuck,
    ],
    [null, null, false],
  );
  const hung = readWorking({ ...base, stuckFor: 700, gpuPercent: 2.5 });
  assert.deepEqual([hung.stuckFor, hung.gpuPercent], [700, 2.5]);
  // A zero is a real reading; anything else that is not a finite number is not one.
  assert.equal(readWorking({ ...base, gpuPercent: 0 }).gpuPercent, 0);
  for (const bad of ['700', NaN, Infinity, null, {}, -1]) {
    assert.equal(readWorking({ ...base, stuckFor: bad }).stuckFor, null);
  }
  for (const bad of ['5', NaN, Infinity, null, {}]) {
    assert.equal(readWorking({ ...base, gpuPercent: bad }).gpuPercent, null);
  }
});

test('the chip sentence says busy, quiet, or nothing', () => {
  assert.equal(
    chipSentence(readWorking({ basis: 'exact', since: 1, gpuPercent: 96.4 })),
    'The graphics chip is busy (96%), so it is still computing.',
  );
  assert.equal(
    chipSentence(readWorking({ basis: 'exact', since: 1, gpuPercent: 4.9 })),
    'The graphics chip is quiet right now (4%).',
  );
  assert.equal(
    chipSentence(readWorking({ basis: 'exact', since: 1, gpuPercent: 5 })),
    'The graphics chip is busy (5%), so it is still computing.',
  );
  assert.equal(chipSentence(readWorking({ basis: 'exact', since: 1 })), '');
});

test('a timed-out drain says when BloomGauge restarts Darkbloom by itself', () => {
  const at = 1000 + 30 * 60;
  const soon = workingLine(w({ autoForceAt: at + 14 * 60 + 5 }), null, at);
  assert.equal(
    soon.sub,
    'Takes no new work. Restarts Darkbloom in 15 min if it is still running',
  );
  assert.equal(
    workingLine(w({ autoForceAt: at }), null, at).sub,
    'Restarting Darkbloom now. The request is dropped, unpaid',
  );
  assert.equal(workingLine(w(), null, at).sub, 'Paid when it finishes');
  assert.equal(readWorking({ basis: 'exact', since: 1, autoForceAt: 'x' }).autoForceAt, null);
});
