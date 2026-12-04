import test from 'node:test';
import assert from 'node:assert/strict';

// typical-mac.ts has no local imports; the table's bin edges are read to check they are the same bins.
const {
  loadBandText,
  readTypicalNow,
  TYPICAL_BINS,
  TYPICAL_MIN_HOURS,
  TYPICAL_MIN_MACS,
  typicalAt,
  windowText,
  readTypicalBand,
  typicalGroupText,
  TYPICAL_BAND_MIN_HOURS,
} = await import('./typical-mac.ts');
const { PAY_ZONE_BIN_EDGES } = await import('./pay-zone-table.ts');

const GEMMA = 'gemma-4-26b-qat-4bit';
const EDGES = [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2];
const bin = (usd, hours = 12, macs = 9, window = 24) => ({
  usd,
  hours,
  macs,
  window,
});
// What native/typical_mac.py sent for an M5 Pro 48 GB on Gemma from the public file of Oct 26 17Z
// (bins 0.1-0.25, 0.25-0.5 and 0.5-0.75 had three or more fresh hours; none from 0.75 up).
const SENT = {
  at: 1793034000,
  edges: EDGES,
  models: {
    [GEMMA]: [
      null,
      bin(0.00436, 12),
      bin(0.01548, 4),
      bin(0.03123, 3),
      null,
      null,
      null,
      null,
    ],
  },
};

test('the load bins are the zone table’s', () => {
  assert.deepEqual(EDGES, PAY_ZONE_BIN_EDGES);
  assert.equal(TYPICAL_BINS, PAY_ZONE_BIN_EDGES.length);
});

test('a figure at a load is the bin the load falls in, and none where the bin has too few fresh hours', () => {
  const typical = readTypicalNow(SENT);
  const at = (load) => typicalAt(typical, GEMMA, load);
  assert.deepEqual(at(0.3), { ...bin(0.01548, 4), low: 0.25, high: 0.5 });
  assert.equal(at(0.25).usd, 0.01548); // a bin starts at its lower edge
  assert.equal(at(0.2499).usd, 0.00436);
  assert.equal(at(0.5).usd, 0.03123);
  assert.equal(at(0.7499).usd, 0.03123);
  // Andrew's Mac, Oct 26 17:01Z: Gemma at a load of 0.86 read "shared ≈$0.16" beside its own
  // $0.044. That bin has no fresh figure, so the row shows none, not a made-up number.
  assert.equal(at(0.86), null);
  assert.equal(at(1.2), null);
  assert.equal(at(5), null);
  assert.equal(at(0), null);
  assert.equal(at(0.05), null);
});

test('no model, no load, a load below zero or not a number, or a model it has none for: nothing', () => {
  const typical = readTypicalNow(SENT);
  assert.equal(typicalAt(typical, 'other', 0.3), null);
  assert.equal(typicalAt(typical, null, 0.3), null);
  assert.equal(typicalAt(typical, undefined, 0.3), null);
  assert.equal(typicalAt(typical, GEMMA, null), null);
  assert.equal(typicalAt(typical, GEMMA, undefined), null);
  assert.equal(typicalAt(typical, GEMMA, -0.1), null);
  assert.equal(typicalAt(typical, GEMMA, NaN), null);
  assert.equal(typicalAt(typical, GEMMA, Infinity), null);
  assert.equal(typicalAt(null, GEMMA, 0.3), null);
  assert.equal(typicalAt(undefined, GEMMA, 0.3), null);
  // A model id that is a property of every object is not a model.
  for (const name of ['constructor', '__proto__', 'toString', 'hasOwnProperty'])
    assert.equal(typicalAt(typical, name, 0.3), null, name);
});

test('the busiest bin is open at the top', () => {
  const bins = Array(8).fill(null);
  bins[7] = bin(0.12, 5, 7, 48);
  const typical = readTypicalNow({ ...SENT, models: { [GEMMA]: bins } });
  assert.deepEqual(typicalAt(typical, GEMMA, 2), {
    ...bin(0.12, 5, 7, 48),
    low: 2,
    high: null,
  });
  assert.equal(typicalAt(typical, GEMMA, 9).usd, 0.12);
  assert.equal(typicalAt(typical, GEMMA, 1.99), null);
});

test('a reading keeps only what is well formed and well supported', () => {
  const read = (bins) =>
    readTypicalNow({ ...SENT, models: { [GEMMA]: bins } })?.models[GEMMA];
  const good = bin(0.02);
  const row = (b) => [b, ...Array(7).fill(null)];
  assert.deepEqual(read(row(good)), row(good));
  assert.equal(TYPICAL_MIN_HOURS, 3);
  assert.equal(TYPICAL_MIN_MACS, 5);
  // Fewer fresh hours or Macs than the backend's floors: dropped, whatever a backend sends.
  assert.equal(read(row(bin(0.02, 2))), undefined);
  assert.equal(read(row(bin(0.02, 3, 4))), undefined);
  assert.deepEqual(read(row(bin(0.02, 3, 5))), row(bin(0.02, 3, 5)));
  for (const bad of [
    { ...good, usd: -0.01 },
    { ...good, usd: NaN },
    { ...good, usd: '0.02' },
    { ...good, usd: null },
    { ...good, hours: '12' },
    { ...good, macs: undefined },
    { ...good, window: 0 },
    { ...good, window: Infinity },
    'x',
    7,
    [],
    true,
  ])
    assert.equal(read(row(bad)), undefined, JSON.stringify(bad));
  // A $0 hour is a figure ("typical Mac now ≈$0.00"), not a missing one.
  assert.equal(read(row(bin(0)))[0].usd, 0);
  // One bad bin costs only itself.
  const two = read([bin(0.01), { ...good, usd: NaN }, ...Array(6).fill(null)]);
  assert.equal(two[0].usd, 0.01);
  assert.equal(two[1], null);
});

test('a reading that is not the eight bins of this card is nothing at all', () => {
  const ok = readTypicalNow(SENT);
  assert.equal(ok.at, SENT.at);
  assert.deepEqual(ok.edges, EDGES);
  assert.notEqual(ok.edges, SENT.edges); // a copy
  for (const bad of [
    null,
    undefined,
    'x',
    7,
    [],
    {},
    { ...SENT, at: 'now' },
    { ...SENT, at: NaN },
    { ...SENT, edges: undefined },
    { ...SENT, edges: EDGES.slice(1) },
    { ...SENT, edges: [...EDGES, 3] },
    { ...SENT, edges: [1, ...EDGES.slice(1)] },
    { ...SENT, edges: [0, 0.25, 0.1, 0.5, 0.75, 1, 1.5, 2] },
    { ...SENT, edges: [0, 0.1, 0.25, 0.25, 0.75, 1, 1.5, 2] },
    { ...SENT, edges: [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, NaN] },
    { ...SENT, models: undefined },
    { ...SENT, models: [] },
  ])
    assert.equal(readTypicalNow(bad), null, JSON.stringify(bad));
  // A model with the wrong number of bins, or none left, is left out, not the others.
  const mixed = readTypicalNow({
    ...SENT,
    models: {
      [GEMMA]: SENT.models[GEMMA],
      short: [bin(0.1), null],
      empty: Array(8).fill(null),
      text: 'x',
    },
  });
  assert.deepEqual(Object.keys(mixed.models), [GEMMA]);
  // A model named __proto__ (an own key of parsed JSON) is skipped, never set as the prototype.
  const proto = JSON.parse(
    `{"__proto__": ${JSON.stringify(Array(8).fill(bin(0.1)))}}`,
  );
  const skipped = readTypicalNow({ ...SENT, models: proto });
  assert.deepEqual(skipped.models, {});
  assert.equal(Object.getPrototypeOf(skipped.models), Object.prototype);
  // A reading with no figure at all is still a reading (a model in a wave has none).
  assert.deepEqual(readTypicalNow({ ...SENT, models: {} }).models, {});
});

test('the words: the loads a figure covers and the hours it read', () => {
  const words = (load) =>
    loadBandText(
      typicalAt(
        readTypicalNow({
          ...SENT,
          models: { [GEMMA]: Array(8).fill(bin(0.02)) },
        }),
        GEMMA,
        load,
      ),
    );
  assert.equal(words(0.05), 'a load below 0.1');
  assert.equal(words(0.3), 'a load of 0.25 to 0.5');
  assert.equal(words(1), 'a load of 1 to 1.5');
  assert.equal(words(2.5), 'a load of 2 or more');
  assert.equal(windowText(24), 'the last day');
  assert.equal(windowText(48), 'the last two days');
  assert.equal(windowText(36), 'the last 36 hours');
});

test('the typical Mac’s range is read only when it stands on enough (Andrew, Oct 28)', () => {
  // What typical_mac.typical_band sent for an M5 Pro 48 GB on Gemma, Oct 28 21Z.
  const sent = {
    low: 0.00197,
    mid: 0.01454,
    high: 0.08392,
    hours: 15,
    macs: 5,
    window: 24,
    group: 'M5 Pro|48',
  };
  assert.deepEqual(readTypicalBand(sent), sent);
  assert.equal(TYPICAL_BAND_MIN_HOURS, 10);
  for (const bad of [
    null,
    'x',
    { ...sent, hours: 9 },
    { ...sent, macs: 4 },
    { ...sent, low: 0.02 }, // above the middle
    { ...sent, high: Number.NaN },
    { ...sent, low: -1 },
    { ...sent, window: 0 },
    { ...sent, group: 'M5 Pro' },
    { ...sent, group: '<b>' },
  ])
    assert.equal(readTypicalBand(bad), null, JSON.stringify(bad));
  assert.equal(typicalGroupText('M5 Pro|48'), 'M5 Pro 48 GB Macs');
  assert.equal(typicalGroupText('M5 Pro|all'), 'M5 Pro Macs');
});
