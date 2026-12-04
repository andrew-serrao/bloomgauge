import test from 'node:test';
import assert from 'node:assert/strict';

const {
  readExpected,
  expectedByModel,
  asPayEstimate,
  rangeText,
  expectedWords,
  bandOf,
  groupBandOf,
  bandText,
  BAND_MEASURED_HOURS,
  rankOnExpected,
} = await import('./expected-pay.ts');
const { defaultShown, hasScore } = await import('./model-scores.ts');
const { estimateText } = await import('./pay-zones.ts');

const row = (over = {}) => ({
  usdPerHour: 0.013,
  low: 0.0043,
  high: 0.039,
  tier: 'own',
  label: 'Your recent pay',
  switchable: true,
  basis: { source: 'own', windowMinutes: 1440, warmHours: 6 },
  asOf: 1793000000,
  horizonSeconds: 3600,
  change: null,
  flags: [],
  ...over,
});

test('a row reads as served; anything malformed is left out, never shown', () => {
  const e = readExpected(row());
  assert.equal(e.usdPerHour, 0.013);
  assert.equal(e.tier, 'own');
  assert.equal(e.switchable, true);
  assert.equal(e.windowMinutes, 1440);
  assert.equal(readExpected(null), null);
  assert.equal(readExpected(row({ usdPerHour: NaN })), null);
  assert.equal(readExpected(row({ usdPerHour: -1 })), null);
  assert.equal(readExpected(row({ low: 0.05 })), null);
  assert.equal(readExpected(row({ tier: 'mystery' })), null);
  // The rough tier is never switchable, whatever the row says.
  assert.equal(
    readExpected(row({ tier: 'network', switchable: true })).switchable,
    false,
  );
  assert.equal(readExpected(row({ change: 'sideways' })).change, null);
  // The stretch the band holds: 3-hour pay rates say so; missing or bad is not said.
  assert.equal(readExpected(row()).bandHours, null);
  const basis = { source: 'own', windowMinutes: 1440 };
  assert.equal(readExpected(row({ basis: { ...basis, bandHours: 3 } })).bandHours, 3);
  assert.equal(readExpected(row({ basis: { ...basis, bandHours: 0 } })).bandHours, null);
  const rate = readExpected(row({ basis: { ...basis, bandHours: 3 } }));
  assert.equal(
    expectedWords('Gemma 4', rate),
    'Gemma 4: about 1.3¢ per hour serving now (0.4 to 3.9¢ in most 3-hour stretches), from what your Mac was paid on it over the last 3 and 24 hours.',
  );
  // The model running now is priced at its last hour (Andrew, Oct 29).
  assert.equal(rate.lastHour, false);
  const running = readExpected(row({ basis: { ...basis, bandHours: 3, lastHour: 0.013 } }));
  assert.equal(running.lastHour, true);
  assert.equal(
    expectedWords('Gemma 4', running),
    'Gemma 4: about 1.3¢ per hour serving now (0.4 to 3.9¢ in most 3-hour stretches), from what your Mac was paid on it over the last hour.',
  );
  assert.equal(readExpected(row({ tier: 'class', basis: { ...basis, lastHour: 0.013 } })).lastHour, false);
});

test('the insights report gives one expected pay per model, none where it has none', () => {
  const map = expectedByModel({
    models: [
      { id: 'a', expected: row() },
      { id: 'b', expected: null },
      { id: 'c' },
      { id: 'd', expected: row({ usdPerHour: 'x' }) },
    ],
  });
  assert.deepEqual([...map.keys()], ['a']);
  assert.equal(expectedByModel(null).size, 0);
  assert.equal(expectedByModel({ models: 'x' }).size, 0);
});

test('the Overview row estimate: own and class keep their tier, the network one is a rough guide', () => {
  const own = asPayEstimate(readExpected(row()));
  assert.equal(own.usd, 0.013);
  assert.equal(own.basis, 'own');
  assert.equal(own.scale, undefined);
  const net = asPayEstimate(
    readExpected(row({ tier: 'network', label: 'Rough estimate' })),
  );
  assert.equal(net.basis, 'starting');
  assert.equal(net.scale, true);
  assert.equal(
    asPayEstimate(readExpected(row({ tier: 'class' }))).basis,
    'class',
  );
});

test('the words carry the range and what the number stands on', () => {
  const money = (usd) => `${(usd * 100).toFixed(1)}¢`;
  assert.equal(
    estimateText(asPayEstimate(readExpected(row())), money, () => ''),
    'Your recent pay: about 1.3¢/h over the next hour (0.4¢ to 3.9¢)',
  );
  const rated = row({ basis: { source: 'own', windowMinutes: 1440, bandHours: 3 } });
  assert.equal(
    estimateText(asPayEstimate(readExpected(rated)), money, () => ''),
    'Your recent pay: about 1.3¢/h now (0.4¢ to 3.9¢ in most 3-hour stretches)',
  );
  const e = readExpected(row({ tier: 'class', label: 'Macs like yours' }));
  assert.equal(rangeText(e), '0.4 to 3.9¢');
  assert.equal(
    expectedWords('Gemma 4', e),
    'Gemma 4: about 1.3¢ per hour serving over the next hour (0.4 to 3.9¢), from what Macs like yours are being paid on it now, priced by tokens.',
  );
  const paid = readExpected(
    row({ tier: 'class', basis: { source: 'shared', windowMinutes: 60 } }),
  );
  assert.equal(paid.paid, true);
  assert.equal(e.paid, false);
  assert.match(
    expectedWords('Gemma 4', paid),
    /from what Macs like yours were paid on it over the last few hours\.$/,
  );
  assert.equal(paid.spread, null);
  const measured = readExpected(
    row({ tier: 'class', basis: { source: 'shared', windowMinutes: 60, spread: 2.7 } }),
  );
  assert.equal(measured.spread, 2.7);
  assert.match(
    expectedWords('Gemma 4', measured),
    /paid on it over the last few hours; the range is how far one of their hours usually strayed from that\.$/,
  );
  const ranged = readExpected(
    row({ tier: 'class', basis: { source: 'shared', windowMinutes: 60, spread: 5.8, range: [0.09, 3], bandHours: 3 } }),
  );
  assert.equal(ranged.bandHours, 3);
  assert.equal(bandOf(ranged).rough, false);
  assert.match(
    expectedWords('Gemma 4', ranged),
    /the range is where 8 in 10 of their 3-hour stretches landed against that\.$/,
  );
  assert.equal(
    readExpected(row({ tier: 'class', basis: { source: 'list', spread: 2.7 } })).spread,
    null,
  );
  assert.match(
    expectedWords('Gemma 4', readExpected(row({ change: 'up' }))),
    /It has been rising\.$/,
  );
});

test('a band reads its typical hour and scored hours; a typical outside the band, or a bad count, is left out', () => {
  const e = readExpected(row({ low: 0.006, high: 0.024, mid: 0.0146, scored: 36 }));
  assert.equal(e.mid, 0.0146);
  assert.equal(e.scored, 36);
  // Rows from a Mac that does not measure bands yet read as before: no typical, no count.
  const old = readExpected(row());
  assert.equal(old.mid, null);
  assert.equal(old.scored, null);
  assert.equal(readExpected(row({ mid: 0.5 })).mid, null);
  assert.equal(readExpected(row({ mid: 0.001 })).mid, null);
  assert.equal(readExpected(row({ scored: -2 })).scored, null);
  assert.equal(readExpected(row({ scored: 'many' })).scored, null);
});

test('the band in cents: typical where measured, the estimate where not; rough under the measured hours or on the network tier', () => {
  const own = readExpected(row({ usdPerHour: 0.0182, low: 0.01, high: 0.024, mid: 0.0146, scored: 36 }));
  assert.deepEqual(bandOf(own), { low: 1, mid: 1.46, high: 2.4, rough: false });
  const noMid = readExpected(row({ usdPerHour: 0.0182, low: 0.01, high: 0.024, scored: 36 }));
  assert.equal(bandOf(noMid).mid, 1.82);
  const few = readExpected(row({ scored: BAND_MEASURED_HOURS - 1 }));
  assert.equal(bandOf(few).rough, true);
  assert.equal(bandOf(readExpected(row({ scored: BAND_MEASURED_HOURS }))).rough, false);
  // No count at all (today's Macs): the tier decides.
  assert.equal(bandOf(readExpected(row())).rough, false);
  assert.equal(bandOf(readExpected(row({ tier: 'network', switchable: false }))).rough, true);
});

test('the Next hr cell reads a band as a range, the unit once, no ≈', () => {
  const t = (low, high) => bandText({ low, high });
  assert.equal(t(0.1, 0.24), '10–24¢');
  assert.equal(t(0.0062, 0.0216), '0.6–2.2¢');
  assert.equal(t(0.0003, 0.005), '0–0.5¢');
  assert.equal(t(0.00001, 0.0003), 'under 0.1¢');
  assert.equal(t(0.1, 0.1004), '10¢');
});

// "Which model pays best" and "What pays now" rank on the expected pay (rankOnExpected), the figure the
// Overview's rows, the bars and the Analysis table show, not the saved load priced by the curve.
const ranked = (id, score, serving = false) => ({ id, score, load: 1, blend: 2, serving });
const exp = (usdPerHour, tier = 'own') => readExpected(row({ usdPerHour, low: usdPerHour / 3, high: usdPerHour * 3, tier }));

test('the ranking is re-scored on the expected pay in cents, best first, ties by id', () => {
  // The old figures say a leads (and b reads 0.1 where its recent hours paid 18 cents).
  const old = [ranked('a', 9), ranked('b', 0.1, true), ranked('c', 4)];
  const out = rankOnExpected(old, new Map([['a', exp(0.02)], ['b', exp(0.18)], ['c', exp(0.02)]]));
  assert.deepEqual(out.map((r) => [r.id, r.score]), [['b', 18], ['a', 2], ['c', 2]]);
  // The models, the serving flag and the rest of each row are the ranking's own.
  assert.equal(out[0].serving, true);
  assert.equal(out[0].load, 1);
  assert.deepEqual(old.map((r) => r.score), [9, 0.1, 4]);
});

test('a model with no expected pay has no figure, after every model with one, and is not priced from the curve', () => {
  const old = [ranked('a', 9), ranked('b', 8), ranked('c', 7)];
  const out = rankOnExpected(old, new Map([['c', exp(0.01)]]));
  assert.deepEqual(out.map((r) => [r.id, r.score]), [['c', 1], ['a', null], ['b', null]]);
  assert.deepEqual(rankOnExpected(old, new Map()).map((r) => r.score), [null, null, null]);
  assert.equal(out.find(hasScore).id, 'c');
  assert.equal(rankOnExpected([], new Map([['c', exp(0.01)]])).length, 0);
});

test('the rough network guess is never first, however high; it keeps its place after the best firm one', () => {
  const old = [ranked('a', 1), ranked('b', 1), ranked('c', 1), ranked('d', 1)];
  const map = new Map([
    ['a', exp(0.5, 'network')],
    ['b', exp(0.01, 'class')],
    ['c', exp(0.3, 'network')],
    ['d', exp(0.02, 'own')],
  ]);
  assert.deepEqual(rankOnExpected(old, map).map((r) => r.id), ['d', 'a', 'c', 'b']);
  // No firm model at all: the rough one leads rather than nothing.
  assert.deepEqual(
    rankOnExpected(old.slice(0, 1), new Map([['a', exp(0.5, 'network')]])).map((r) => r.id),
    ['a'],
  );
});

test('the chart starts with the best five by expected pay and the model this Mac serves', () => {
  const old = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((id) => ranked(id, 1, id === 'g'));
  const map = new Map(old.map((r, i) => [r.id, exp(0.001 * (7 - i))]));
  map.set('f', exp(0.5));
  assert.deepEqual(defaultShown(rankOnExpected(old, map)), ['f', 'a', 'b', 'c', 'd', 'g']);
});

test('a rough band gives way to the typical Mac’s range, marked as theirs (Andrew, Oct 28)', () => {
  const typical = {
    low: 0.002,
    mid: 0.0145,
    high: 0.084,
    hours: 15,
    macs: 5,
    window: 24,
    group: 'M5 Pro|48',
  };
  const read = expectedByModel({
    models: [
      { id: 'a', expected: row({ scored: 4, mid: 0.012 }), typical },
      { id: 'b', expected: row({ scored: 40, mid: 0.012 }), typical },
      { id: 'c', expected: row({ scored: 4, mid: 0.012 }) },
      {
        id: 'd',
        expected: row({ scored: 4 }),
        typical: { ...typical, hours: 3 },
      },
    ],
  });
  assert.deepEqual(read.get('a').group, typical);
  const a = groupBandOf(read.get('a'));
  const r = (v) => Math.round(v * 1e6) / 1e6;
  assert.deepEqual(
    [r(a.low), r(a.mid), r(a.high), a.rough, a.group],
    [0.2, 1.3, 8.4, false, typical],
  );
  // The dot is the Manager's figure (usdPerHour), never the typical Mac's middle.
  // A range that does not hold the Manager's figure is not drawn around it.
  const off = groupBandOf({ ...read.get('a'), usdPerHour: 0.2 });
  assert.equal(off.group, null);
  assert.equal(off.rough, true);
  // Step 2 (real pay of Macs like yours) keeps its own band over the list-price range.
  const paid = groupBandOf({ ...read.get('a'), tier: 'class', paid: true });
  assert.equal(paid.group, null);
  // Measured on this Mac: its own band, whatever Macs like it did.
  const b = groupBandOf(read.get('b'));
  assert.deepEqual(
    { ...b, group: undefined },
    { ...bandOf(read.get('b')), group: undefined },
  );
  assert.equal(b.group, null);
  // No range from other Macs (none sent, or too few hours): the rough band as before.
  for (const id of ['c', 'd']) {
    const g = groupBandOf(read.get(id));
    assert.equal(g.rough, true);
    assert.equal(g.group, null);
  }
});

test('a paid band whose spread was measured from Macs like yours is drawn solid (#160)', () => {
  const paid = (basis) =>
    readExpected(
      row({
        tier: 'class',
        label: 'Macs like yours',
        scored: 0,
        mid: 0.012,
        basis,
      }),
    );
  const measured = paid({ source: 'shared', spread: 2.7 });
  assert.equal(measured.spread, 2.7);
  assert.equal(bandOf(measured).rough, false);
  // Paid but at the default x/÷4, or list-priced, or the network guess: still "too few hours".
  assert.equal(bandOf(paid({ source: 'shared' })).rough, true);
  assert.equal(bandOf(paid({ source: 'class', spread: 2.7 })).rough, true);
  assert.equal(
    bandOf(
      readExpected(
        row({ tier: 'network', label: 'Rough estimate', scored: 0 }),
      ),
    ).rough,
    true,
  );
  // The typical Mac's range never replaces it.
  const g = groupBandOf({
    ...measured,
    group: {
      low: 0.001,
      mid: 0.01,
      high: 0.1,
      hours: 15,
      macs: 5,
      window: 24,
      group: 'M5 Max|128',
    },
  });
  assert.equal(g.group, null);
  assert.equal(g.rough, false);
});
