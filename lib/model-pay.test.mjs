import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { readZonesView, rowEstimate, zoneTable } =
  await import('./pay-zones.ts');
const { bandCentsText, centsText, payEstimator, toLoad, toPay } =
  await import('./model-pay.ts');
const { rankModels, smoothSeries } = await import('./model-scores.ts');

const GEMMA = 'gemma-4-26b-qat-4bit';
const GPT = 'gpt-oss-20b';
// Andrew's Mac, Oct 1 (the pay_curves of lib/pay-zones.test.mjs): a gemma hour pays well above gpt's.
const view = readZonesView({
  cell: 'M5 Pro|48',
  payCurves: {
    saturation: 2,
    floor: 0.01,
    models: {
      [GEMMA]: {
        level: 0.166459,
        exponent: 0.65,
        factor: 1,
        hours: 311.9,
        periods: 697,
        minPressure: 0.06,
        maxPressure: 2.25,
      },
      [GPT]: {
        level: 0.02147,
        exponent: 0.5336,
        factor: 0.6449,
        hours: 36,
        periods: 94,
        minPressure: 0.15,
        maxPressure: 2.16,
      },
    },
  },
});

test('a busy gpt-oss still pays far less than a quieter gemma', () => {
  const pay = payEstimator(view);
  const gpt = pay(GPT, 2);
  const gemma = pay(GEMMA, 0.5);
  assert.ok(gpt > 0 && gemma > 0);
  assert.ok(gemma > 2 * gpt, `${gemma} vs ${gpt}`);
  // More load pays more, for the same model.
  assert.ok(pay(GEMMA, 1) > pay(GEMMA, 0.25));
});

test('no curve, row or starting curve: no estimate; a bad load is none', () => {
  const pay = payEstimator(view);
  assert.equal(pay('unknown-model', 1), null);
  assert.equal(pay(GEMMA, -1), null);
  assert.equal(pay(GEMMA, Number.NaN), null);
});

test('toPay turns each reading into cents an hour and keeps gaps', () => {
  const pay = payEstimator(view);
  const report = {
    at: 1000,
    serving: [GPT],
    // The old score is load x blend: gpt 2 x 0.1, gemma 0.5 x 0.07.
    models: [
      { id: GPT, blend: 0.1 },
      { id: GEMMA, blend: 0.07 },
      { id: 'nameless', blend: null },
    ],
    history: [
      { at: 400, scores: { [GPT]: 0.2, [GEMMA]: 0.035, nameless: 5 } },
      { at: 700, scores: { [GEMMA]: 0.035, other: 1 } },
    ],
  };
  const out = toPay(report, pay);
  assert.deepEqual(out.models, [
    { id: GPT, blend: null },
    { id: GEMMA, blend: null },
    { id: 'nameless', blend: null },
  ]);
  assert.deepEqual(out.serving, [GPT]);
  assert.ok(Math.abs(out.history[0].scores[GPT] - pay(GPT, 2) * 100) < 1e-9);
  assert.ok(
    Math.abs(out.history[0].scores[GEMMA] - pay(GEMMA, 0.5) * 100) < 1e-9,
  );
  // No blend, no load: the model is left out, not read as 0.
  assert.equal(Object.hasOwn(out.history[0].scores, 'nameless'), false);
  assert.equal(Object.hasOwn(out.history[1].scores, 'other'), false);
  assert.equal(Object.hasOwn(out.history[1].scores, GPT), false);
  // Ranked as pay, gemma now sits above gpt although gpt's old score was 5.7x higher.
  const rank = rankModels(out, 3600);
  assert.deepEqual(
    rank.map((r) => r.id),
    [GEMMA, GPT],
  );
  assert.equal(rank[0].load, null);
  assert.deepEqual(
    smoothSeries(out.history, GEMMA, 3600).map((p) => p.score !== null),
    [true, true],
  );
});

test('a saved load is the load behind a reading, so a list price that moved cannot skew it', () => {
  const pay = payEstimator(view);
  // Today's blend for gpt is 0.1; the reading was saved when it was 0.2 (score 2 x 0.2 = 0.4).
  const report = {
    at: 1000,
    serving: [],
    models: [{ id: GPT, blend: 0.1 }],
    history: [
      { at: 400, scores: { [GPT]: 0.4 }, loads: { [GPT]: 2 } },
      // An older Mac sends none: the score over today's blend, as before (here, load 4).
      { at: 700, scores: { [GPT]: 0.4 } },
      // A load that is not a number is not used.
      { at: 800, scores: { [GPT]: 0.4 }, loads: { [GPT]: Number.NaN } },
    ],
  };
  const out = toPay(report, pay);
  assert.ok(Math.abs(out.history[0].scores[GPT] - pay(GPT, 2) * 100) < 1e-9);
  assert.ok(Math.abs(out.history[1].scores[GPT] - pay(GPT, 4) * 100) < 1e-9);
  assert.ok(Math.abs(out.history[2].scores[GPT] - pay(GPT, 4) * 100) < 1e-9);
  const load = toLoad(report);
  assert.deepEqual(
    load.history.map((r) => r.scores[GPT]),
    [2, 4, 4],
  );
  // A saved load needs no blend at all: a model with no list price today still has its load.
  const noPrice = { ...report, models: [{ id: GPT, blend: null }] };
  assert.equal(toLoad(noPrice).history[0].scores[GPT], 2);
  assert.equal(toLoad(noPrice).history[1].scores[GPT], undefined);
  assert.ok(toPay(noPrice, pay).history[0].scores[GPT] > 0);
  assert.equal(toPay(noPrice, pay).history[1].scores[GPT], undefined);
});

test('centsText', () => {
  assert.equal(centsText(0), '0¢');
  assert.equal(centsText(0.04), '<0.1¢');
  assert.equal(centsText(0.05), '0.1¢');
  assert.equal(centsText(3.46), '3.5¢');
  assert.equal(centsText(9.94), '9.9¢');
  assert.equal(centsText(9.95), '10¢');
  assert.equal(centsText(12.4), '12¢');
});

// Andrew's Mac, Oct 20 (the numbers its diagnostic printed): GPT-OSS's own curve, from 13.5 hours,
// said 8 cents an hour at load 1.8 all day, where Macs like his earn 1.7 and he measured under 2.
const bin = (v) => (v == null ? [0, null] : [40, v]);
const busy = readZonesView({
  cell: 'M5 Pro|48',
  classZones: {
    generatedAt: 1_790_900_000,
    classes: {
      'M5 Pro|48': {
        typical: null,
        typicalWindows: 0,
        models: {
          [GPT]: [null, null, null, null, 0.0139, 0.0158, 0.0173, 0.0222].map(
            bin,
          ),
        },
      },
    },
  },
  payCurves: {
    saturation: 2,
    floor: 0.01,
    models: {
      [GPT]: {
        level: 0.055818,
        exponent: 0.6896,
        factor: 1.0226,
        hours: 13.47,
        periods: 38,
        minPressure: 0.4597,
        maxPressure: 3.5414,
      },
    },
  },
});

test('a model not served is held to twice what Macs like yours earn on it', () => {
  const curve = payEstimator(busy)(GPT, 1.8);
  assert.ok(curve > 0.08 && curve < 0.09, `${curve}`);
  const held = payEstimator(busy, [GEMMA])(GPT, 1.8);
  assert.ok(Math.abs(held - 2 * 0.0173) < 1e-9, `${held}`);
  // Above the top of the class row's loads the bin is the last one, still held.
  assert.ok(Math.abs(payEstimator(busy, [])(GPT, 3) - 2 * 0.0222) < 1e-9);
});

test('a model this Mac serves is priced on its own earnings, and a curve with no class bin behind it is no estimate', () => {
  assert.equal(
    payEstimator(busy, [GPT])(GPT, 1.8),
    payEstimator(busy)(GPT, 1.8),
  );
  // 0.6 has no class bin (under 12 windows): a model not served has no estimate there,
  // one served keeps its curve.
  assert.equal(payEstimator(busy, [GEMMA])(GPT, 0.6), null);
  assert.equal(
    payEstimator(busy, [GPT])(GPT, 0.6),
    payEstimator(busy)(GPT, 0.6),
  );
});

test("Load now, by model: a model not served is held to the class's bin; a served one is not", () => {
  const zones = { kind: 'zones', source: 'own', cell: null, top: 2 };
  const table = zoneTable(busy.classZones);
  const price = (serving, cell) =>
    rowEstimate(
      GPT,
      zones,
      busy.payCurves.models[GPT],
      busy.payCurves,
      // Joining at 1.8 requests with no warm Mac: pressure 1.8.
      { serving, pressure: 1.8, load: 1.8, warm: 0 },
      table,
      null,
      cell,
    );
  // Its own curve: 8 cents an hour.
  assert.ok(price(false).usd > 0.08);
  assert.ok(Math.abs(price(false, 'M5 Pro|48').usd - 2 * 0.0173) < 1e-9);
  assert.equal(price(true, 'M5 Pro|48').usd, price(true).usd);
  // No class row for the Mac: no figure rather than the curve.
  assert.equal(price(false, null), null);
  assert.equal(price(false, 'M9 Max|512'), null);
});

test('a band in cents: the unit once, whole cents from 10, a zero low end, one figure where both ends read the same', () => {
  assert.equal(bandCentsText(10, 24), '10–24¢');
  assert.equal(bandCentsText(0.62, 2.16), '0.6–2.2¢');
  assert.equal(bandCentsText(1.6, 5.6), '1.6–5.6¢');
  assert.equal(bandCentsText(0.03, 0.48), '0–0.5¢');
  assert.equal(bandCentsText(0.01, 0.04), 'under 0.1¢');
  assert.equal(bandCentsText(9.97, 10.2), '10¢');
});
