import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const {
  bestModel,
  choose,
  hasData,
  modelOk,
  ratio,
  rangeText,
  readStandIn,
  standInLabel,
  strategyLab,
} = await import('./similar-class.ts');

// The same cases run in native/test_similar_class.py against similar_class.py.
const cases = JSON.parse(
  fs.readFileSync(
    new URL('../native/similar_class_cases.json', import.meta.url),
    'utf8',
  ),
);

test('the shared stand-in cases (similar_class.py answers the same)', () => {
  for (const c of cases.choose) {
    const got = choose(c.cell, c.candidates, c.needGB ?? null);
    if (c.expect === null) assert.equal(got, null, c.why);
    else {
      assert.deepEqual(
        [got?.cell, got?.step, got?.for, got?.low, got?.high],
        [c.expect.cell, c.expect.step, c.cell, 0.6, 1.7],
        c.why,
      );
    }
  }
  for (const c of cases.ratio)
    assert.ok(Math.abs(ratio(c.cell, c.standIn) - c.ratio) < 1e-4, c.cell);
  for (const c of cases.hasData) {
    assert.equal(hasData(c.models), c.expect, JSON.stringify(c.models));
    assert.equal(bestModel(c.models), c.best, JSON.stringify(c.models));
  }
  for (const c of cases.modelOk)
    assert.equal(modelOk(c.model, c.cell, c.standIn), c.expect, c.cell);
  for (const c of cases.label) assert.equal(standInLabel(c.standIn), c.expect);
});

test('the rule is swappable; the never-pairs hold whatever the rule', () => {
  const any = (mac, pool) => [pool[pool.length - 1], 9];
  assert.deepEqual(
    choose('M3 Max|64', ['M4 Max|64', 'M3 Max|128'], null, any)?.cell,
    'M3 Max|128',
  );
  assert.equal(choose('M5 Max|48', ['M5 Max|36'], null, any), null);
  assert.equal(choose('M5 Ultra|256', ['M5 Max|128'], null, any), null);
  assert.equal(choose('M4 Pro|24', ['M4 Pro|48'], null, any), null);
  assert.equal(typeof strategyLab, 'function');
});

test('scaled figures read as a ×0.6–1.7 range', () => {
  const money = (v) => `$${v.toFixed(2)}`;
  assert.equal(rangeText(0.08, money), 'about $0.05–0.14');
  assert.equal(
    rangeText(0.08, (v) => `${v.toFixed(2)} USD`),
    'about 0.05 USD–0.14 USD',
  );
  const s = choose('M3 Max|64', ['M4 Max|64']);
  assert.equal(s.ratio, Math.round((400 / 546) * 1e4) / 1e4);
});

test('a server stand-in is read defensively', () => {
  assert.deepEqual(
    readStandIn({ cell: 'M5 Max|64', for: 'M5 Max|128', step: 2, ratio: 1 }),
    {
      cell: 'M5 Max|64',
      for: 'M5 Max|128',
      step: 2,
      ratio: 1,
      low: 0.6,
      high: 1.7,
    },
  );
  assert.equal(readStandIn({ cell: 'M5 Max|all', for: 'M5 Max|128' }), null);
  assert.equal(readStandIn(null), null);
  assert.equal(readStandIn({ cell: 'M5 Max|64', for: 'x' }), null);
  assert.equal(
    readStandIn({ cell: 'M5 Max|64', for: 'M5 Max|128', ratio: -1 }).ratio,
    1,
  );
});
