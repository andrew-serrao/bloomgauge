// Pay at each load, estimated (Andrew, Oct 20): the public line, scaled to this Mac, capped at
// what this Mac makes when kept busy.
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
const {
  MIN_RATIO_HOURS,
  capped,
  ceilingUSD,
  collectStretches,
  estimateAt,
  modelPeaks,
  ownRatio,
  peaksDue,
  promptPerOutput,
  readStoredPeaks,
} = await import('./pay-estimate.ts');

const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';

/** One session of `minutes` one-minute samples from `start`, each at `rate` tokens a second. */
const session = (id, models, start, rates) => ({
  sessions: [{ id, models }],
  samples: rates.map((rate60, i) => ({
    at: start + i * 60,
    rate60,
    sessionId: id,
  })),
});

test('a busy stretch is ten minutes of one model with output every minute', () => {
  const into = new Map();
  const t0 = 1_760_000_400; // a UTC ten-minute boundary
  // The first reading of the session is left out; then nine busy minutes at 20 tokens a second.
  collectStretches(session(1, [QWEN], t0, Array(10).fill(20)), into);
  assert.deepEqual(into.get(QWEN), [1200]);
  // A minute with no output: not a busy stretch.
  collectStretches(
    session(2, [QWEN], t0, [20, 20, 20, 0, 20, 20, 20, 20, 20, 20]),
    into,
  );
  // Two models loaded at once share the Mac: left out.
  collectStretches(
    session(3, [QWEN, 'gemma-4-26b'], t0, Array(10).fill(40)),
    into,
  );
  // Too few readings in the stretch (a hole): left out.
  collectStretches(
    session(4, [QWEN], t0, [20, 20, 20, 20, 20, null, null, null, null, null]),
    into,
  );
  assert.deepEqual(into.get(QWEN), [1200]);
  assert.equal(into.size, 1);
  for (const bad of [null, {}, { samples: 'x' }]) collectStretches(bad, into);
  assert.deepEqual(into.get(QWEN), [1200]);
});

test('the peak needs an hour of busy stretches and is their 90th percentile', () => {
  const rates = [800, 900, 1000, 1100, 1200, 3000];
  assert.deepEqual(modelPeaks(new Map([[QWEN, rates.slice(0, 5)]])), {});
  // Nearest rank: the 90th percentile of six is the sixth.
  assert.deepEqual(modelPeaks(new Map([[QWEN, rates]])), { [QWEN]: 3000 });
  const ten = [...Array(9).fill(1000), 9000];
  assert.deepEqual(modelPeaks(new Map([[QWEN, ten]])), { [QWEN]: 1000 });
});

test('the ceiling: output an hour at the list price, prompts at the network’s ratio', () => {
  // 1,500 output tokens a minute (25 a second) of Qwen 3.8: 90,000 an hour at $2.20 per million
  // is 19.8¢, and 6.7 prompt tokens each at $0.035 add 2.1¢.
  const usd = ceilingUSD(1500, 0.035, 2.2, 6.7);
  assert.ok(Math.abs(usd - (90000 * (2.2 + 6.7 * 0.035)) / 1e6) < 1e-12);
  assert.ok(Math.abs(usd - 0.2191) < 1e-3);
  for (const args of [
    [null, 0.035, 2.2, 6.7],
    [0, 0.035, 2.2, 6.7],
    [1500, null, 2.2, 6.7],
    [1500, 0.035, Number.NaN, 6.7],
    [1500, 0.035, 2.2, -1],
  ])
    assert.equal(ceilingUSD(...args), null);
  assert.ok(
    Math.abs(
      promptPerOutput({ promptTokens: 15.95e9, outputTokens: 2.37e9 }) - 6.73,
    ) < 0.01,
  );
  assert.equal(promptPerOutput({ promptTokens: 5, outputTokens: 0 }), null);
  assert.equal(promptPerOutput(null), null);
});

test('this Mac against the public line: hours weighted, from 5 hours, kept within range', () => {
  const line = (bin) => [0.001, 0.005, 0.01, 0.02, 0.03, 0.04, 0.05, 0.05][bin];
  // 8 half-hours at twice the line, 4 at the line: (2 x 8 + 1 x 4) / 12 of the line's dollars.
  const bins = [
    [0, null],
    [0, null],
    [8, 0.02],
    [4, 0.02],
    [0, null],
    [0, null],
    [0, null],
    [0, null],
  ];
  const r = ownRatio(bins, line);
  assert.equal(r.hours, 6);
  assert.ok(
    Math.abs(r.value - (8 * 0.02 + 4 * 0.02) / (8 * 0.01 + 4 * 0.02)) < 1e-12,
  );
  // Under MIN_RATIO_HOURS: none.
  assert.equal(MIN_RATIO_HOURS, 5);
  assert.equal(
    ownRatio(
      [
        [0, null],
        [0, null],
        [8, 0.02],
      ],
      line,
    ),
    null,
  );
  // A Mac far above a diluted class row is held at 5x; far below at 0.2x.
  assert.equal(
    ownRatio(
      [
        [0, null],
        [12, 0.5],
      ],
      line,
    ).value,
    5,
  );
  assert.equal(
    ownRatio(
      [
        [0, null],
        [12, 0.00001],
      ],
      line,
    ).value,
    0.2,
  );
  assert.equal(ownRatio(undefined, line), null);
});

test('the estimate never falls with load and never passes the ceiling', () => {
  const line = (load) => 0.03 * Math.min(load, 2) ** 0.6;
  const e = {
    line,
    from: 'public',
    ratio: { value: 5, hours: 12 },
    ceiling: { usd: 0.2, perMinute: 1500, promptPerOutput: 6.7 },
  };
  let before = 0;
  for (const load of [0.1, 0.3, 0.6, 1, 1.25, 1.75, 2.5]) {
    const at = estimateAt(e, load);
    assert.ok(at >= before && at <= 0.2);
    before = at;
  }
  assert.ok(Math.abs(estimateAt(e, 0.5) - 5 * line(0.5)) < 1e-12);
  assert.equal(capped(e, 0.5), false);
  assert.equal(estimateAt(e, 1.75), 0.2);
  assert.equal(capped(e, 1.75), true);
  // No ratio and no ceiling: the line itself.
  assert.equal(estimateAt({ ...e, ratio: null, ceiling: null }, 1), line(1));
  assert.equal(estimateAt(null, 1), null);
  assert.equal(estimateAt({ ...e, line: () => null }, 1), null);
});

test('the kept peaks are read defensively and refreshed daily', () => {
  const store = (v) => ({ getItem: () => v });
  assert.deepEqual(
    readStoredPeaks(
      store(
        JSON.stringify({ at: 10, peaks: { [QWEN]: 1500, bad: -1, x: 'y' } }),
      ),
    ),
    { at: 10, peaks: { [QWEN]: 1500 } },
  );
  for (const v of [null, 'nope', '[]', JSON.stringify({ at: 'x', peaks: {} })])
    assert.equal(readStoredPeaks(store(v)), null);
  assert.equal(
    readStoredPeaks({
      getItem: () => {
        throw Error('blocked');
      },
    }),
    null,
  );
  assert.equal(peaksDue(null, 100), true);
  assert.equal(peaksDue({ at: 100, peaks: {} }, 100 + 3600), false);
  assert.equal(peaksDue({ at: 100, peaks: {} }, 100 + 86400), true);
});
