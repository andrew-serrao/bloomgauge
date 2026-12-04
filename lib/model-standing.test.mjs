// The model-by-model standing: reading the API defensively and the words the page puts on a row.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
// The bundler's resolution: extensionless .ts imports between lib files.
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

const { readStanding } = await import('./optimizer-manager.ts');
const {
  firstJobSource,
  firstJobText,
  hoursText,
  macsText,
  ownText,
  peerText,
  standingLine,
} =
  await import('./model-standing.ts');

const row = (over = {}) => ({
  model: 'Qwen3.5-9B',
  state: 'waiting',
  text: 'Load 0.41 of 0.5 · 4 Macs like yours run it (needs 5)',
  by: null,
  ownUsdPerHour: 0.061,
  ownHours: 3.2,
  peerUsdPerHour: 0.05,
  peerMacs: 4,
  load: 0.41,
  switchAt: 0.5,
  firstJobSeconds: 180,
  firstJobOwn: true,
  ...over,
});

test('readStanding keeps good rows, drops unreadable ones and an unknown state', () => {
  const out = readStanding({
    note: 'On battery.',
    rows: [
      row(),
      { model: 'x' },
      row({ state: 'sleeping' }),
      row({ model: 'g', state: 'home', text: 'Home model' }),
    ],
  });
  assert.deepEqual(
    out.rows.map((r) => r.model),
    ['Qwen3.5-9B', 'g'],
  );
  assert.equal(out.note, 'On battery.');
  assert.equal(out.rows[0].peerMacs, 4);
});

test('readStanding is null for an older backend or garbage', () => {
  for (const v of [
    undefined,
    null,
    'x',
    {},
    { rows: [] },
    { rows: [{ nope: 1 }] },
  ])
    assert.equal(readStanding(v), null);
});

test('numbers come through as null when they are not finite', () => {
  const [r] = readStanding({
    rows: [row({ ownUsdPerHour: 'a', peerMacs: NaN, by: 'robot' })],
  }).rows;
  assert.equal(r.ownUsdPerHour, null);
  assert.equal(r.peerMacs, null);
  assert.equal(r.by, null);
});

test('the line under a model says what it waits for; home, switching and serving say it in the chip', () => {
  assert.match(standingLine(row()), /4 Macs like yours run it/);
  assert.equal(standingLine(row({ state: 'home' })), null);
  assert.equal(standingLine(row({ state: 'switching' })), null);
  assert.equal(
    standingLine(row({ state: 'serving', by: 'rule' })),
    'By your rule',
  );
  assert.equal(standingLine(row({ state: 'serving', by: 'pay' })), 'By pay');
  assert.equal(standingLine(row({ state: 'serving', by: null })), null);
});

test('money and counts read as the page shows them', () => {
  assert.equal(ownText(row()), '$0.061/h');
  assert.equal(peerText(row({ peerUsdPerHour: 0.0042 })), '$0.0042/h');
  assert.equal(ownText(row({ ownUsdPerHour: null })), null);
  assert.equal(hoursText(3.2), '3.2 h');
  assert.equal(hoursText(120), '120 h');
  assert.equal(macsText(1), '1 Mac');
  assert.equal(macsText(4), '4 Macs');
});

test('first job reads in minutes and says whose figure it is', () => {
  const [mine, typical, quick] = readStanding({
    rows: [
      row(),
      row({ model: 'b', firstJobSeconds: 300, firstJobOwn: false }),
      row({ model: 'c', firstJobSeconds: 40 }),
    ],
  }).rows;
  assert.equal(firstJobText(mine), '3 min');
  assert.equal(firstJobSource(mine), 'your Mac');
  assert.equal(firstJobText(typical), '5 min');
  assert.equal(firstJobSource(typical), 'typical');
  assert.equal(firstJobText(quick), '1 min');
  // An older backend sends none.
  const [old] = readStanding({
    rows: [row({ firstJobSeconds: undefined, firstJobOwn: undefined })],
  }).rows;
  assert.equal(firstJobText(old), null);
  assert.equal(firstJobSource(old), 'typical');
});
