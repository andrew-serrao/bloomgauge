import assert from 'node:assert/strict';
import { test } from 'node:test';
import { accuracyView, inTen, validAccuracy } from './accuracy-card.ts';

const PICK = {
  hit: 0.69,
  stay: 0.86,
  lost: 1.7,
  best: 8.2,
  macs: 8,
  hours: 100,
};
const RANGE = { held: 0.63, macs: 7, hours: 132 };
const score = (o) => ({
  scope: 'type',
  name: 'M5 Max|64',
  since: 0,
  until: 3 * 86400,
  pick: PICK,
  range: RANGE,
  ...o,
});

test('accuracy: N in 10, this exact type else its chip, evidence from the larger half', () => {
  assert.equal(inTen(0.69), 7);
  assert.equal(inTen(0.04), 0);
  assert.equal(inTen(0.96), 9);
  assert.equal(inTen(1), 10);
  const v = accuracyView({ cell: 'M5 Max|64', score: score() });
  assert.deepEqual(
    {
      kind: v.kind,
      pill: v.pill,
      macs: v.macs,
      hours: v.hours,
      days: v.days,
      who: v.who,
      bars: v.bars,
    },
    {
      kind: 'scored',
      pill: 'M5 Max 64 GB',
      macs: 8,
      hours: 132,
      days: 3,
      who: 'Macs like yours',
      bars: 2,
    },
  );
  const chip = accuracyView({
    cell: 'M5 Pro|48',
    score: score({ scope: 'chip', name: 'M5 Pro', range: null }),
  });
  assert.equal(chip.pill, 'M5 Pro Macs');
  assert.equal(chip.who, 'M5 Pro Macs, any memory');
  assert.equal(chip.hours, 100);
});

test('accuracy: no file, or too little evidence, shows no score', () => {
  assert.equal(accuracyView(null).kind, 'loading');
  assert.equal(
    accuracyView({ cell: 'M5 Pro|48', score: null }).kind,
    'no-file',
  );
  const thin = accuracyView({
    cell: 'M5 Ultra|256',
    score: score({ scope: null, name: null, pick: null, range: null }),
  });
  assert.deepEqual(thin, { kind: 'thin', pill: 'M5 Ultra 256 GB' });
});

test('accuracy: only well-formed answers are used', () => {
  assert.ok(validAccuracy({ cell: null, score: null }));
  assert.ok(validAccuracy({ cell: 'M5 Max|64', score: score() }));
  assert.ok(
    !validAccuracy({
      cell: 'M5 Max|64',
      score: score({ pick: { ...PICK, hit: 1.2 } }),
    }),
  );
  assert.ok(
    !validAccuracy({
      cell: 'M5 Max|64',
      score: score({ range: { held: 0.5 } }),
    }),
  );
  assert.ok(!validAccuracy(null));
});
