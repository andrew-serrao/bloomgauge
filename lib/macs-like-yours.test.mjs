import test from 'node:test';
import assert from 'node:assert/strict';
import {
  caveats,
  classLabel,
  discountByLoadedShare,
  loadedShareFor,
  methodMix,
  methodNote,
  noLoadedMacs,
  loadedPay,
  readModelLoaded,
  readViewLoaded,
  weekMix,
  competition,
  demandNow,
  lastDay,
  macCompare,
  meanUsd,
  median,
  multiDetail,
  multiGemmaLower,
  multiGroup,
  pairLine,
  multiNone,
  multiRowFor,
  multiSpan,
  multiSummary,
  networkPoints,
  orderModels,
  payByDemand,
  payEstimate,
  quantile,
  ratioLabel,
  readViewMulti,
  readViewStandIn,
  standInRange,
  sinceDay,
  typicalDay,
  typicalNote,
  validNetworkView,
  zeroShare,
} from './macs-like-yours.ts';

const H = 3600;
const START = 1_790_640_000; // Wed Sep 30 2026 00:00 UTC
const HOURS = 169; // 7 days + the current hour
const NOW = START + 168 * H + 1200; // 20 minutes into the grid's last (current) hour
const utcHour = (at) => new Date(at * 1000).getUTCHours();
const empty = () => Array(HOURS).fill(null);
const at = (slot) => START + slot * H;
const slotOf = (t) => (t - START) / H;
const near = (a, b, eps = 1e-9) =>
  assert.ok(Math.abs(a - b) <= eps, `${a} != ${b}`);

function model(over = {}) {
  return {
    id: 'gemma-4-26b-qat-4bit',
    fits: true,
    why: null,
    priced: true,
    cls: 'M5 Pro|48',
    fallback: false,
    publishedHours: 0,
    macs: empty(),
    reqH: empty(),
    reqMed: empty(),
    zero: empty(),
    usdH: empty(),
    usdNext: empty(),
    local: Array(HOURS).fill(0),
    pressure: empty(),
    warm: empty(),
    pressureNow: null,
    pressureNowAt: null,
    pressureNowSource: null,
    own: [],
    ...over,
  };
}

test('quantiles interpolate between ranks (R type 7)', () => {
  assert.equal(quantile([], 0.5), null);
  assert.equal(quantile([3], 0.25), 3);
  assert.equal(quantile([1, 2, 3, 4, 5, 6, 7], 0.25), 2.5);
  assert.equal(quantile([1, 2, 3, 4, 5, 6, 7], 0.75), 5.5);
  assert.equal(median([4, 1, 3, 2]), 2.5);
});

test('metric 1/4: the typical day is the median ± IQR by hour of day over the last 7 days', () => {
  const v = empty();
  // 05:00 UTC on each of the 7 complete days: 1..7. 06:00 on two days only.
  for (let d = 0; d < 7; d++) v[d * 24 + 5] = d + 1;
  v[6] = 10;
  v[30] = 20;
  // The current hour (slot 168, 00:00) is never part of the typical day.
  v[168] = 999;
  const day = typicalDay(START, v, NOW, utcHour);
  assert.equal(day.length, 24);
  assert.deepEqual(day[5], { hour: 5, median: 4, q1: 2.5, q3: 5.5, n: 7 });
  assert.deepEqual(day[6], { hour: 6, median: null, q1: null, q3: null, n: 2 });
  assert.equal(day[0].n, 0);
  // Older than 7 days: left out (a day later, the first 05:00 value has gone).
  const later = typicalDay(START, v, NOW + 86400, utcHour);
  assert.equal(later[5].n, 6);
  assert.equal(later[5].median, 4.5);
});

test('the last 24 hours end at the current hour and carry the typical band', () => {
  const v = empty();
  for (let d = 0; d < 7; d++) v[d * 24 + 5] = d + 1;
  v[168] = 3; // current hour, from B33
  v[149] = 8; // day 6, 05:00: inside the last 24 hours and the typical day
  const points = lastDay(START, v, NOW, utcHour);
  assert.equal(points.length, 24);
  assert.equal(points[23].at, at(168));
  assert.equal(points[23].value, 3);
  assert.equal(points[0].at, at(145));
  const five = points.find((p) => utcHour(p.at) === 5);
  assert.equal(five.value, 8);
  assert.deepEqual(five.band, [2.5, 5.5]);
  assert.equal(five.median, 4);
  assert.equal(points.find((p) => utcHour(p.at) === 7).band, null);
});

test('metric 2: zero share per hour, and its 7-day average', () => {
  const zero = empty();
  for (let i = 0; i < 168; i++) zero[i] = i % 2 ? 0.5 : 0.1;
  zero[167] = 0.4;
  const z = zeroShare(START, zero, NOW);
  assert.equal(z.last, 0.4);
  assert.equal(z.lastAt, at(167));
  assert.equal(z.hours, 168);
  near(z.average, (83 * 0.5 + 84 * 0.1 + 0.4) / 168);
  // Nothing in the last 3 hours: no "last hour" figure.
  const old = empty();
  old[100] = 0.2;
  assert.equal(zeroShare(START, old, NOW).last, null);
});

test('metric 3: competition is the latest class count and network warm Macs', () => {
  const macs = empty(),
    warm = empty();
  macs[160] = 9;
  macs[167] = 8;
  warm[166] = 98.4;
  const c = competition(model({ macs, warm }), START, NOW);
  assert.deepEqual(c, { classMacs: 8, networkWarm: 98.4 });
  assert.deepEqual(competition(model(), START, NOW), {
    classMacs: null,
    networkWarm: null,
  });
});

test('metric 4: $/h estimate, its 7-day average and n/(n+1) if one more Mac joined', () => {
  const usdH = empty(),
    usdNext = empty(),
    macs = empty();
  for (let i = 0; i < 168; i++) {
    macs[i] = i < 84 ? 3 : 9;
    usdH[i] = i < 84 ? 0.04 : 0.08;
    usdNext[i] = (usdH[i] * macs[i]) / (macs[i] + 1);
  }
  const m = model({ usdH, usdNext, macs });
  const p = payEstimate(m, START, NOW);
  near(p.average, 0.06);
  near(p.averageNext, (84 * 0.03 + 84 * 0.072) / 168);
  assert.equal(p.last, 0.08);
  assert.equal(p.hours, 168);
  assert.ok(p.averageNext < p.average);
  // No list price: no $ at all.
  assert.deepEqual(payEstimate({ ...m, priced: false }, START, NOW), {
    last: null,
    lastAt: null,
    average: null,
    averageNext: null,
    hours: 0,
    since: null,
  });
  near(meanUsd(START, usdH, at(84), at(168)), 0.08);
});

test('metric 5: pay vs demand bins, only bins with at least 20 class-hours', () => {
  const usdH = empty(),
    pressure = empty();
  let i = 0;
  const put = (n, p, usd) => {
    for (let k = 0; k < n; k++, i++) {
      pressure[i] = p;
      usdH[i] = usd;
    }
  };
  put(30, 0.1, 0.05);
  put(19, 0.6, 0.2); // 19 hours: left out
  put(10, 0.25, 0.06); // the 0.25 boundary goes up a bin...
  put(10, 0.49, 0.08); // ...20 hours in 0.25–0.5
  put(25, 2, 0.3); // 2 exactly: the top bin
  put(5, 1.5, null); // no estimate: not a class-hour
  usdH[i] = 0.9; // an estimate without a demand reading: not counted
  const bins = payByDemand(model({ usdH, pressure }));
  assert.deepEqual(
    bins.map((b) => [b.label, b.hours]),
    [
      ['0–0.25', 30],
      ['0.25–0.5', 20],
      ['2+', 25],
    ],
  );
  near(bins[0].usd, 0.05);
  near(bins[1].usd, 0.07);
  near(bins[2].usd, 0.3);
  assert.deepEqual(payByDemand(model({ usdH, pressure, priced: false })), []);
  assert.equal(payByDemand(model({ usdH, pressure }), 31).length, 0);
});

test('metric 6: demand now vs the usual for this hour (7-day median), and the spike caveat', () => {
  const pressure = empty();
  // The current hour is 00:00 UTC: the same hour on the 7 days before.
  [0.2, 0.3, 0.3, 0.4, 0.1, 0.3, 0.5].forEach((p, d) => (pressure[d * 24] = p));
  pressure[1] = 9; // other hours of day don't count
  const m = model({ pressure, pressureNow: 0.6 });
  const d = demandNow(m, START, NOW, utcHour);
  assert.deepEqual(d, { now: 0.6, usual: 0.3, days: 7, spike: true });
  assert.equal(
    demandNow({ ...m, pressureNow: 0.59 }, START, NOW, utcHour).spike,
    false,
  );
  assert.equal(
    demandNow({ ...m, pressureNow: null }, START, NOW, utcHour).spike,
    false,
  );
  // Fewer than 3 days of this hour: no usual level, no spike claim.
  const thin = empty();
  thin[0] = 0.1;
  thin[24] = 0.1;
  assert.deepEqual(
    demandNow(model({ pressure: thin, pressureNow: 5 }), START, NOW, utcHour),
    { now: 5, usual: null, days: 2, spike: false },
  );
  assert.equal(
    caveats.spike,
    'Spikes like this usually fade within 25 minutes.',
  );
});

test('metric 7: this Mac vs the class estimate needs 30 ready minutes an hour and 10 such hours', () => {
  const usdH = empty(),
    local = Array(HOURS).fill(1); // B33 hours: the class without this Mac
  for (let i = 0; i < 168; i++) usdH[i] = 0.06;
  usdH[50] = null; // too few other Macs that hour
  const own = [];
  for (let i = 100; i < 109; i++) own.push([at(i), 0.072, 3600]); // 9 full hours at 1.2x
  own.push([at(120), 0.5, 1799]); // under 30 ready minutes: left out
  own.push([at(50), 0.5, 3600]); // no class estimate: left out
  own.push([at(10) + 1, 0.5, 3600]); // not an hour slot: left out
  const m = model({ usdH, own, local });
  assert.equal(macCompare(m, START), null); // 9 hours
  own.push([at(130), 0.036, 1800]); // the 10th: exactly 30 minutes at 1.2x
  const c = macCompare(model({ usdH, own, local }), START);
  assert.equal(c.hours, 10);
  near(c.ratio, 1.2);
  near(c.readyHours, 9.5);
  assert.equal(ratioLabel(c.ratio), '1.2×');
  assert.equal(ratioLabel(0.55), '0.6×');
  // Estimates of 0 can't be compared with; unpriced models never are.
  assert.equal(
    macCompare(
      model({ usdH: usdH.map((v) => (v === null ? null : 0)), own, local }),
      START,
    ),
    null,
  );
  assert.equal(
    macCompare(model({ usdH, own, local, priced: false }), START),
    null,
  );
});

test('metric 7 compares only with B33 hours, the class without this Mac; never the file’s', () => {
  const usdH = empty(),
    local = Array(HOURS).fill(0);
  for (let i = 0; i < 168; i++) usdH[i] = 0.06;
  const own = [];
  for (let i = 100; i < 120; i++) own.push([at(i), 0.072, 3600]);
  // All 20 hours are the file's (which includes this Mac): no comparison at all.
  assert.equal(macCompare(model({ usdH, own, local }), START), null);
  // B33 covers 12 of them: those, and only those, count.
  for (let i = 108; i < 120; i++) local[i] = 1;
  for (let i = 100; i < 108; i++) usdH[i] = 0.5; // file hours, far off: ignored
  const c = macCompare(model({ usdH, own, local }), START);
  assert.equal(c.hours, 12);
  near(c.ratio, 1.2);
});

test('the response validator', () => {
  const view = {
    status: 'ok',
    at: NOW,
    cell: 'M5 Pro|48',
    chip: 'M5 Pro',
    memoryGB: 48,
    hosted: {
      ready: true,
      generatedAt: NOW,
      fetchedAt: NOW,
      error: null,
      triedAt: NOW,
      nextTry: NOW + H,
    },
    local: { used: false, since: null },
    catalog: true,
    start: START,
    hours: HOURS,
    currentModel: null,
    models: [model(), { id: 'big', fits: false, why: 'size' }],
  };
  assert.equal(validNetworkView(view), true);
  assert.equal(
    validNetworkView({ ...view, models: [model({ usdH: [1] })] }),
    false,
  );
  assert.equal(
    validNetworkView({ ...view, models: [model({ own: [[1, 2]] })] }),
    false,
  );
  assert.equal(validNetworkView({ ...view, status: 'other' }), false);
  assert.equal(validNetworkView({ ...view, hours: 0 }), false);
  assert.equal(validNetworkView(null), false);
});

test('Demand & earnings on a new install: the network points, labelled as theirs', () => {
  const usdH = empty(),
    reqH = empty(),
    pressure = empty();
  usdH[3] = 0.05;
  reqH[3] = 120;
  pressure[3] = 0.4;
  usdH[4] = 0.06; // no demand reading: no point
  const m = model({ usdH, reqH, pressure });
  assert.deepEqual(networkPoints(m, START, 'usdPerHour'), [
    { at: at(3), pressure: 0.4, value: 0.05 },
  ]);
  assert.deepEqual(networkPoints(m, START, 'requestsPerMinute'), [
    { at: at(3), pressure: 0.4, value: 2 },
  ]);
  assert.deepEqual(networkPoints(m, START, 'tokensPerSecond'), []);
  assert.deepEqual(
    networkPoints({ ...m, priced: false }, START, 'usdPerHour'),
    [],
  );
  assert.deepEqual(
    networkPoints({ id: 'x', fits: false, why: 'size' }, START, 'usdPerHour'),
    [],
  );
  assert.deepEqual(networkPoints(undefined, START, 'usdPerHour'), []);
});

test('models are never ordered by pay: this Mac’s model first, then by name; misfits last', () => {
  const rich = model({ id: 'b-rich', usdH: Array(HOURS).fill(9) });
  const order = orderModels(
    [
      rich,
      model({ id: 'a-poor' }),
      { id: 'a-big', fits: false, why: 'size' },
      model({ id: 'c-mine' }),
    ],
    'c-mine',
    (id) => id,
  );
  assert.deepEqual(
    order.map((m) => m.id),
    ['c-mine', 'a-poor', 'b-rich', 'a-big'],
  );
});

test('the spec’s caveats and class labels', () => {
  assert.match(
    caveats.listPrice,
    /^Estimate at list price, not what you’ll be paid\./,
  );
  assert.equal(
    caveats.newcomer,
    'A Mac switching to this model usually earns less than this, at least at first.',
  );
  assert.match(caveats.gemma, /still gets Gemma work, but less of it/);
  assert.doesNotMatch(caveats.gemma, /pays only Macs/);
  assert.match(caveats.base, /Base rewards aren’t included/);
  assert.equal(
    caveats.fallback('M5 Pro|48'),
    'Too few M5 Pro 48 GB Macs run this model alone, so these numbers are for all M5 Pro Macs, any memory.',
  );
  assert.equal(classLabel('M5 Pro|48'), 'M5 Pro 48 GB');
  assert.equal(classLabel('M4|all'), 'M4, any memory');
  assert.equal(classLabel(null), 'Macs like yours');
  // Nothing on this page projects a day or a month, or names a top Mac.
  const text = JSON.stringify(caveats) + caveats.fallback('M5 Pro|48');
  assert.doesNotMatch(
    text,
    /\/ ?day|per day|\/ ?month|per month|you could earn|top Mac|max(imum)? requests|switch to/i,
  );
});

test('the spec check: metric 4 for M5 Pro 48 (Strategy Lab, replay 03–14 UTC Oct 1: gemma ≈ $0.080/h, qwen3.6 ≈ $0.034/h)', () => {
  // The replay sample's published M5 Pro|48 hours 03–14 UTC (work/strategy-lab-2026-10-01/
  // network-sample-replay-blob.json as regenerated 10:35 CT Oct 1, after BK Release's fix
  // 595e7df), as /api/network/view carries them; Strategy Lab's references are within 5%.
  const cases = [
    [
      [
        0.0248, 0.0946, 0.0693, 0.0771, 0.0451, 0.0754, 0.0753, 0.122, 0.085,
        0.111, 0.092, 0.0839,
      ],
      0.08,
      0.079625,
    ],
    [
      [
        0.0625, 0.0613, 0.016, 0.0144, 0.00968, 0.0205, 0.0308, 0.0216, 0.0253,
        0.044, 0.054, 0.0457,
      ],
      0.034,
      0.033815,
    ],
  ];
  for (const [usd, ref, ours] of cases) {
    const usdH = empty();
    usd.forEach((v, i) => (usdH[156 + i] = v));
    const p = payEstimate(model({ usdH }), START, NOW);
    assert.equal(p.hours, 12);
    near(p.average, ours, 1e-5);
    assert.ok(Math.abs(p.average / ref - 1) < 0.05, `${p.average} vs ${ref}`);
  }
});

test('a stand-in class: read defensively, its $ as a ×0.6–1.7 range, labelled as theirs', () => {
  const sent = {
    cell: 'M5 Max|64',
    for: 'M5 Max|128',
    step: 2,
    ratio: 1,
    low: 0.6,
    high: 1.7,
    label:
      'Estimated from M5 Max 64 GB Macs (no public data yet for M5 Max 128 GB)',
  };
  assert.deepEqual(readViewStandIn(sent), { ...sent, ownData: false });
  assert.equal(readViewStandIn({ ...sent, ownData: true }).ownData, true);
  assert.equal(
    caveats.standInModel(
      { cell: 'M4 Max|64', for: 'M3 Max|64' },
      'Gemma 4 26B',
    ),
    'Too few M3 Max 64 GB Macs run Gemma 4 26B alone yet, so these figures are estimated from M4 Max 64 GB Macs. Their $ figures are scaled to this Mac’s memory speed and shown as a range; real pay can be well outside it.',
  );
  assert.equal(readViewStandIn(null), null);
  assert.equal(readViewStandIn({ ...sent, cell: 'M5 Max|all' }), null);
  assert.equal(readViewStandIn({ ...sent, label: 5 }), null);
  assert.equal(readViewStandIn({ ...sent, low: -1 }).low, 0.6);
  const [lo, hi] = standInRange(0.1, sent);
  near(lo, 0.06);
  near(hi, 0.17);
  assert.equal(standInRange(null, sent), null);
  assert.match(
    caveats.standIn(sent),
    /^Estimated from M5 Max 64 GB Macs \(no public data yet for M5 Max 128 GB\)\. Their \$ figures are scaled/,
  );
  // The validator accepts a view with one (and an older one without).
  const view = {
    status: 'ok',
    at: NOW,
    cell: 'M5 Max|128',
    chip: 'M5 Max',
    memoryGB: 128,
    hosted: { ready: true },
    local: { used: false, since: null },
    catalog: true,
    start: START,
    hours: HOURS,
    currentModel: null,
    standIn: sent,
    models: [model({ cls: 'M5 Max|64', standIn: true })],
  };
  assert.equal(validNetworkView(view), true);
  assert.equal(validNetworkView({ ...view, standIn: undefined }), true);
});

// ---------------------------------------------------------------------------------------------
// Several models (B51; MULTI-MODEL-ROW-SPEC.md)

const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const GEMMA = 'gemma-4-26b-qat-4bit';
// The spec's M5 Ultra 256 sample rows (Strategy Lab poll, Sep 29 – Oct 2), as the view sends them.
const mrow = (over = {}) => ({
  gemma: false,
  count: 'all',
  windows: 295,
  macs: 3.6,
  usdH: 0.2523,
  usdHMedian: 0.2501,
  paid: 0.885,
  topModel: QWEN38,
  topModelShare: 0.62,
  ...over,
});
const SAMPLE = [
  mrow(),
  mrow({
    count: '3+',
    windows: 156,
    macs: 3.0,
    usdH: 0.2732,
    usdHMedian: 0.2665,
    paid: 0.862,
    topModelShare: 0.65,
  }),
  mrow({
    count: '2',
    windows: 60,
    macs: 3.1,
    usdH: 0.3043,
    usdHMedian: null,
    paid: 1,
    topModelShare: 0.46,
  }),
  mrow({
    gemma: true,
    windows: 304,
    macs: 3.7,
    usdH: 0.1817,
    usdHMedian: 0.1786,
    paid: 0.984,
    topModel: GEMMA,
    topModelShare: 0.72,
  }),
];
const view = (own, rows = SAMPLE, cell = 'M5 Ultra|256') =>
  readViewMulti({ cell, rows, own });
const usd = (v) => `$${v.toFixed(2)}`;
const name = (id) =>
  ({ [QWEN38]: 'Qwen3.8 27B', [GEMMA]: 'Gemma 4 26B' })[id] ?? id;

test('several models: an older backend or file has no field, so nothing new shows', () => {
  for (const v of [
    undefined,
    null,
    'multi',
    3,
    [],
    { rows: [] },
    { cell: 'M5 Ultra|all', rows: [] },
    { cell: 'M5 Ultra|256' },
  ])
    assert.equal(readViewMulti(v), null);
  assert.equal(multiRowFor(null), null);
  assert.equal(multiRowFor(undefined), null);
  // A view without the field still validates as before.
  assert.equal(
    validNetworkView({
      status: 'waiting',
      at: 1,
      start: 0,
      hours: 1,
      hosted: { ready: false },
      local: { used: false },
      catalog: false,
      models: [],
    }),
    true,
  );
});

test('several models: bad rows are dropped, repeats keep the first, 2 / 3+ only in pairs', () => {
  const good = mrow({ gemma: true, topModel: GEMMA });
  const v = readViewMulti({
    cell: 'M5 Ultra|256',
    own: { models: 4, gemma: false },
    rows: [
      'row',
      { ...good, gemma: 'yes' },
      { ...good, count: '4' },
      { ...good, windows: 49 },
      { ...good, macs: 2.9 },
      { ...good, paid: 1.2 },
      { ...good, usdH: -1 },
      { ...good, usdH: null },
      good,
      { ...good, usdH: 5 },
      mrow({ gemma: true, count: '3+' }), // no Gemma '2' row: dropped
      mrow({ count: '2', topModel: '', topModelShare: 0.5 }),
      mrow({ count: '3+', topModelShare: 1.5 }),
    ],
  });
  assert.deepEqual(
    v.rows.map((r) => [r.gemma, r.count, r.usdH]),
    [
      [true, 'all', 0.2523],
      [false, '2', 0.2523],
      [false, '3+', 0.2523],
    ],
  );
  assert.deepEqual([v.rows[1].topModel, v.rows[1].topModelShare], [null, null]);
  assert.deepEqual(
    [v.rows[2].topModel, v.rows[2].topModelShare],
    [QWEN38, null],
  );
  // This Mac's set: a positive whole count and a Gemma flag, else unknown.
  for (const own of [
    null,
    { models: 0, gemma: false },
    { models: 2.5, gemma: false },
    { models: 3, gemma: 'no' },
    'own',
  ])
    assert.equal(view(own).own, null);
});

test('several models: shown only for a Mac offering 2 or more, its Gemma group and model count', () => {
  // One model, or a set we don't know: nothing (the spec gives no row for one-model Macs).
  assert.equal(multiRowFor(view({ models: 1, gemma: false })), null);
  assert.equal(multiRowFor(view(null)), null);
  // JMe: M5 Ultra 256, 4 models, no Gemma → the 3+ row (both sub-rows published).
  let pick = multiRowFor(view({ models: 4, gemma: false }));
  assert.deepEqual(
    [pick.cell, pick.gemma, pick.models, pick.row.count, pick.row.usdH],
    ['M5 Ultra|256', false, 4, '3+', 0.2732],
  );
  // Two models → the 2 row.
  assert.equal(multiRowFor(view({ models: 2, gemma: false })).row.count, '2');
  // With Gemma: no sub-rows published for that flag → the class's row for it.
  pick = multiRowFor(view({ models: 3, gemma: true }));
  assert.deepEqual(
    [pick.row.gemma, pick.row.count, pick.row.usdH],
    [true, 'all', 0.1817],
  );
  // Only one of the sub-rows (the backend should never send it): the 'all' row.
  pick = multiRowFor(view({ models: 4, gemma: false }, [SAMPLE[0], SAMPLE[1]]));
  assert.equal(pick.row.count, 'all');
  // No row for this Mac's group: row null (the page says so in one line).
  pick = multiRowFor(view({ models: 2, gemma: true }, SAMPLE.slice(0, 3)));
  assert.deepEqual([pick.gemma, pick.row], [true, null]);
  pick = multiRowFor(view({ models: 2, gemma: false }, []));
  assert.deepEqual([pick.cell, pick.row], ['M5 Ultra|256', null]);
});

test('several models: the spec’s wording (Strategy Lab, Oct 2), never the exact set', () => {
  const row = (count, gemma = false) =>
    multiRowFor(view({ models: count === '2' ? 2 : 4, gemma }))?.row;
  assert.equal(multiGroup({ gemma: false, count: 'all' }), 'without Gemma');
  assert.equal(multiGroup({ gemma: true, count: '2' }), '2 models, with Gemma');
  assert.equal(
    multiGroup({ gemma: false, count: '3+' }),
    '3 or more models, without Gemma',
  );
  assert.equal(
    multiSummary(SAMPLE[0], name, usd),
    'Macs like yours running several models (without Gemma): about $0.25/h, had paid work in 89% of 10-minute windows; mostly Qwen3.8 27B.',
  );
  assert.equal(
    multiSummary(row('3+'), name, usd),
    'Macs like yours running several models (3 or more models, without Gemma): about $0.27/h, had paid work in 86% of 10-minute windows; mostly Qwen3.8 27B.',
  );
  assert.equal(
    multiSummary(mrow({ topModel: null, topModelShare: null }), name, usd),
    'Macs like yours running several models (without Gemma): about $0.25/h, had paid work in 89% of 10-minute windows.',
  );
  // A group that never earned: no "$0.00/h", no "mostly" (Strategy Lab, Oct 3).
  const never = mrow({
    usdH: 0,
    usdHMedian: 0,
    paid: 0,
    topModel: null,
    topModelShare: null,
  });
  assert.equal(
    multiSummary(never, name, usd, 'since Oct 2'),
    'Macs like yours running several models (without Gemma) had no paid work since Oct 2.',
  );
  assert.equal(
    multiSummary(never, name, usd, 'in the last 7 days'),
    'Macs like yours running several models (without Gemma) had no paid work in the last 7 days.',
  );
  assert.equal(
    multiSummary(never, name, usd),
    'Macs like yours running several models (without Gemma) had no paid work recently.',
  );
  assert.equal(
    multiDetail('M4 Pro|24', never, name, usd, 'since Oct 2'),
    'M4 Pro 24 GB Macs offering 2 or more models without Gemma · about 3.6 Macs per 10-minute window, 295 windows since Oct 2',
  );
  assert.equal(
    multiDetail('M5 Ultra|256', row('3+'), name, usd, 'in the last 7 days'),
    'M5 Ultra 256 GB Macs offering 3 or more models without Gemma · about 3 Macs per 10-minute window, 156 windows in the last 7 days · median $0.27/h · Qwen3.8 27B earned 65% of their $',
  );
  assert.equal(
    multiDetail('M5 Ultra|256', row('2'), name, usd, 'since Oct 2'),
    'M5 Ultra 256 GB Macs offering 2 models without Gemma · about 3.1 Macs per 10-minute window, 60 windows since Oct 2 · Qwen3.8 27B earned 46% of their $',
  );
  // No known span: no claim about how long.
  assert.equal(
    multiDetail('M5 Ultra|256', SAMPLE[3], name, usd),
    'M5 Ultra 256 GB Macs offering 2 or more models with Gemma · about 3.7 Macs per 10-minute window, 304 windows · median $0.18/h · Gemma 4 26B earned 72% of their $',
  );
  assert.equal(
    multiNone('M5 Ultra|256', false),
    'Not enough M5 Ultra 256 GB Macs run several models without Gemma yet to show figures for them.',
  );
  assert.equal(
    caveats.multiGroup,
    'Figures are request pay at list prices; the base reward isn’t included. Macs are grouped only by whether Gemma is one of their models and by how many models they offer, never by the exact models. Idle Macs count as $0.',
  );
  assert.equal(
    caveats.source(false),
    'Public Darkbloom data for Macs that run one model at a time, at least 3 Macs per hour.',
  );
  assert.equal(
    caveats.source(true),
    'Public Darkbloom data. The model rows are Macs that run one model at a time (at least 3 Macs per hour); Several models covers Macs that offer more than one.',
  );
  // Nothing but the most-served model is ever named.
  const text = [
    multiSummary(SAMPLE[0], name, usd),
    multiDetail('M5 Ultra|256', SAMPLE[0], name, usd),
  ].join(' ');
  assert.ok(!text.includes('+'));
  assert.ok(!/qwen3\.6|gpt/i.test(text));
});

test('several models: the span is the rows’ own (multi_first_hour); “in the last 7 days” only once it covers 7', () => {
  const OCT2 = 1_790_953_200; // Fri Oct 2 2026 15:00 UTC; several-models windows began ~20:30 UTC
  const utcDate = (at) =>
    new Date(at * 1000).toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      timeZone: 'UTC',
    });
  const span = (since, until) =>
    multiSpan(
      readViewMulti({
        cell: 'M5 Ultra|256',
        rows: [],
        own: null,
        since,
        until,
      }),
      utcDate,
    );
  assert.equal(span(OCT2, OCT2 + 20 * H), 'since Oct 2');
  assert.equal(span(OCT2, OCT2 + 6 * 86400 + 23 * H), 'since Oct 2');
  assert.equal(span(OCT2, OCT2 + 7 * 86400), 'in the last 7 days');
  assert.equal(span(OCT2, OCT2 + 9 * 86400), 'in the last 7 days');
  // Unknown, malformed or backwards: no claim.
  for (const [a, b] of [
    [null, null],
    [OCT2, null],
    ['Oct 2', OCT2],
    [OCT2, OCT2],
    [OCT2 + H, OCT2],
  ])
    assert.equal(span(a, b), null);
  assert.equal(multiSpan(null), null);
  // No since/until at all (multi_first_hour missing, null or invalid in the file): plain "N windows".
  for (const extra of [
    {},
    { since: null, until: null },
    { since: 'x', until: OCT2 },
  ]) {
    const v = readViewMulti({
      cell: 'M5 Ultra|256',
      rows: [SAMPLE[3]],
      own: { models: 3, gemma: true },
      ...extra,
    });
    assert.deepEqual([v.since, v.until], [null, null]);
    assert.equal(
      multiDetail('M5 Ultra|256', v.rows[0], name, usd, multiSpan(v, utcDate)),
      'M5 Ultra 256 GB Macs offering 2 or more models with Gemma · about 3.7 Macs per 10-minute window, 304 windows · median $0.18/h · Gemma 4 26B earned 72% of their $',
    );
  }
  const v = readViewMulti({
    cell: 'M5 Ultra|256',
    rows: [SAMPLE[3]],
    own: { models: 3, gemma: true },
    since: OCT2 + 6 * H,
    until: OCT2 + 30 * H,
  });
  assert.match(
    multiDetail('M5 Ultra|256', v.rows[0], name, usd, multiSpan(v, utcDate)),
    /, 304 windows since Oct 2 · /,
  );
  // The default label is this Mac's local date.
  assert.match(
    multiSpan({ since: OCT2, until: OCT2 + H }),
    /^since [A-Z][a-z]{2} \d{1,2}$/,
  );
});

test('several models: the Gemma caveat needs a Gemma set, a same-level no-Gemma row, and 10% lower', () => {
  // $0.18 with Gemma vs $0.25 without, both 'all': 28% lower.
  assert.equal(multiGemmaLower(view({ models: 3, gemma: true })), 'all');
  assert.equal(
    caveats.multiGemma('all'),
    'In this class, Macs with Gemma among their models made less per hour than Macs without it.',
  );
  assert.equal(multiGemmaLower(view({ models: 3, gemma: false })), null); // not a Gemma set
  assert.equal(multiGemmaLower(null), null);
  // No no-Gemma row at the same level: nothing.
  assert.equal(
    multiGemmaLower(view({ models: 3, gemma: true }, [SAMPLE[3]])),
    null,
  );
  assert.equal(
    multiGemmaLower(
      view({ models: 3, gemma: true }, [SAMPLE[1], SAMPLE[2], SAMPLE[3]]),
    ),
    null,
  );
  // Under 10% lower, or higher: nothing.
  const nogemma = mrow({ usdH: 0.2 });
  for (const usdH of [0.181, 0.2, 0.3])
    assert.equal(
      multiGemmaLower(
        view({ models: 3, gemma: true }, [
          nogemma,
          mrow({ gemma: true, usdH }),
        ]),
      ),
      null,
    );
  assert.equal(
    multiGemmaLower(
      view({ models: 3, gemma: true }, [
        nogemma,
        mrow({ gemma: true, usdH: 0.18 }),
      ]),
    ),
    'all',
  );
  // This Mac's own level first: a Gemma 3+ row against the no-Gemma 3+ row (M5 Max 128 shape).
  const max128 = [
    mrow({ usdH: 0.1178 }),
    mrow({ count: '2', usdH: 0.1347 }),
    mrow({ count: '3+', usdH: 0.0918 }),
    mrow({ gemma: true, usdH: 0.0654 }),
    mrow({ gemma: true, count: '2', usdH: 0.1285 }),
    mrow({ gemma: true, count: '3+', usdH: 0.0484 }),
  ];
  assert.equal(multiGemmaLower(view({ models: 4, gemma: true }, max128)), '3+');
  assert.equal(
    caveats.multiGemma('3+'),
    'In this class, Macs offering 3 or more models with Gemma among them made less per hour than those without it.',
  );
  // 2 models: Gemma $0.129 vs $0.135 without is under 10% lower, so nothing (no fallback to 'all').
  assert.equal(multiGemmaLower(view({ models: 2, gemma: true }, max128)), null);
  // No no-Gemma split: this Mac's 2-model row falls back to comparing the 'all' rows.
  assert.equal(
    multiGemmaLower(
      view({ models: 2, gemma: true }, [max128[0], ...max128.slice(3)]),
    ),
    'all',
  );
  assert.equal(
    caveats.multiGemma('2'),
    'In this class, Macs offering 2 models with Gemma among them made less per hour than those without it.',
  );
});

// -- Loaded Macs only (Andrew, Oct 3) -------------------------------------------------------

const viewOf = (models, over = {}) => ({
  status: 'ok',
  at: NOW,
  cell: 'M5 Pro|48',
  chip: 'M5 Pro',
  memoryGB: 48,
  hosted: { ready: true },
  local: { used: true, since: START },
  catalog: true,
  start: START,
  hours: HOURS,
  currentModel: null,
  standIn: null,
  multi: null,
  loaded: null,
  models,
  ...over,
});
/** Hourly values in the last `n` complete hours and the current one. */
const lastHours = (n, value) =>
  Array.from({ length: HOURS }, (_, i) => (i >= HOURS - 1 - n ? value : null));

test('the view’s loaded-only parts are read defensively; an older backend has none', () => {
  assert.equal(readViewLoaded(undefined), null);
  assert.equal(readViewLoaded('x'), null);
  assert.deepEqual(
    readViewLoaded({
      firstHour: START + 15 * H,
      share: {
        'M5 Pro|48': 0.49,
        'M5 Pro|all': 0.5,
        'M4 Pro|24': 0,
        'nonsense|1': 0.3,
        'M5 Max|48': 1.2,
        'M5 Max|64': 'x',
      },
    }),
    {
      firstHour: START + 15 * H,
      share: { 'M5 Pro|48': 0.49, 'M5 Pro|all': 0.5, 'M4 Pro|24': 0 },
    },
  );
  assert.deepEqual(readViewLoaded({ firstHour: 'soon', share: [0.4] }), {
    firstHour: null,
    share: {},
  });
  // Per model: a list of the wrong length is dropped, unknown values read null.
  const m = readModelLoaded(
    model({
      method: [...Array(HOURS - 2).fill('legacy'), 'loaded', 'fresh'],
      loadedMacs: [...Array(HOURS - 1).fill(null), -1],
    }),
    HOURS,
  );
  assert.equal(m.method.at(-2), 'loaded');
  assert.equal(m.method.at(-1), null);
  assert.equal(m.loadedMacs.at(-1), null);
  const short = readModelLoaded(
    model({ method: ['loaded'], loadedMacs: 3 }),
    HOURS,
  );
  assert.equal('method' in short, false);
  assert.equal('loadedMacs' in short, false);
  // Several models: a row keeps its method when it says one.
  const multi = readViewMulti({
    cell: 'M5 Pro|48',
    rows: [
      {
        gemma: false,
        count: 'all',
        windows: 60,
        macs: 4,
        usdH: 0.1,
        paid: 0.8,
        method: 'legacy',
      },
      {
        gemma: true,
        count: 'all',
        windows: 60,
        macs: 4,
        usdH: 0.1,
        paid: 0.8,
        method: 'soon',
      },
    ],
  });
  // A row the site still counts the older way is dropped (Andrew, Oct 6: $ only from Macs with
  // a model loaded); one that doesn't say stays, unlabelled.
  assert.equal(multi.rows.length, 1);
  assert.equal(multi.rows[0].gemma, true);
  assert.equal('method' in multi.rows[0], false);
});

test('$ figures count only Macs with the model loaded: older-count hours are left out', () => {
  const m = readModelLoaded(
    model({
      usdH: Array.from({ length: HOURS }, (_, i) =>
        i < HOURS - 3 ? null : 0.3,
      ),
      usdNext: Array.from({ length: HOURS }, (_, i) =>
        i < HOURS - 3 ? null : 0.2,
      ),
      reqH: Array.from({ length: HOURS }, (_, i) => (i < HOURS - 3 ? null : 9)),
      method: [...Array(HOURS - 2).fill('legacy'), 'loaded', null],
    }),
    HOURS,
  );
  assert.deepEqual(m.usdH.slice(-3), [null, 0.3, 0.3]);
  assert.deepEqual(m.usdNext.slice(-3), [null, 0.2, 0.2]);
  // Requests (not earnings) and hours of unknown method are kept.
  assert.deepEqual(m.reqH.slice(-3), [9, 9, 9]);
  assert.deepEqual(weekMix(viewOf([m]), m), { loaded: 1, legacy: 0 });
  // Nothing counted the older way: the same model back.
  const plain = model({ method: Array(HOURS).fill('loaded') });
  assert.equal(loadedPay(plain), plain);
});

test('the source note says how the 7 days’ hours were counted', () => {
  const both = model({
    usdH: lastHours(40, 0.05),
    method: Array.from({ length: HOURS }, (_, i) =>
      i >= HOURS - 4 ? 'loaded' : i >= HOURS - 41 ? 'legacy' : null,
    ),
  });
  const v = viewOf([both]);
  assert.deepEqual(weekMix(v, both), { loaded: 4, legacy: 37 });
  assert.equal(
    methodNote(weekMix(v, both)),
    '4 of these 41 hours are from Macs that had the model loaded; the others also count Macs that offered it without it loaded.',
  );
  assert.equal(
    methodNote({ loaded: 5, legacy: 0 }),
    'From Macs that had the model loaded.',
  );
  assert.equal(
    methodNote({ loaded: 0, legacy: 5 }),
    'Older figures: these also count Macs that offered the model without it loaded.',
  );
  // Nothing said (an older file): no note.
  assert.equal(
    methodNote(weekMix(v, model({ usdH: lastHours(40, 0.05) }))),
    null,
  );
  assert.equal(methodNote(null), null);
  // Unpriced: the hours with requests count.
  const free = model({
    priced: false,
    reqH: lastHours(5, 10),
    method: lastHours(5, 'loaded'),
  });
  assert.deepEqual(methodMix(free, -Infinity, Infinity, START), {
    loaded: 6,
    legacy: 0,
  });
});

test('no Macs of the class with the model loaded: the share is 0, or none in BloomGauge’s own last day', () => {
  const zero = model({
    macs: lastHours(30, 4),
    usdH: lastHours(30, 0),
    method: lastHours(30, 'legacy'),
  });
  assert.equal(noLoadedMacs(viewOf([zero]), zero), false); // nothing known: as before
  const share0 = viewOf([zero], {
    loaded: { firstHour: null, share: { 'M5 Pro|48': 0, 'M5 Pro|all': 0.4 } },
  });
  assert.equal(noLoadedMacs(share0, zero), true);
  // The chip at any memory has some: its rows aren't "none loaded".
  assert.equal(
    noLoadedMacs(share0, { ...zero, cls: 'M5 Pro|all', fallback: true }),
    false,
  );
  assert.equal(
    caveats.noneLoaded('M5 Pro|48'),
    'No Macs like yours have this model loaded',
  );
  assert.equal(
    caveats.noneLoaded('M4 Max|48', false),
    'No M4 Max 48 GB Macs have this model loaded',
  );
  // BloomGauge's own hours: 3 published hours with no other Mac having it loaded.
  const own = (loaded) =>
    model({
      macs: lastHours(30, 4),
      usdH: lastHours(30, 0),
      method: lastHours(30, 'legacy'),
      loadedMacs: Array.from({ length: HOURS }, (_, i) =>
        i >= HOURS - 4 ? loaded(i) : null,
      ),
    });
  const none = own(() => 0);
  assert.equal(noLoadedMacs(viewOf([none]), none), true);
  const one = own((i) => (i === HOURS - 2 ? 0.5 : 0));
  assert.equal(noLoadedMacs(viewOf([one]), one), false);
  const two = model({
    ...none,
    loadedMacs: Array.from({ length: HOURS }, (_, i) =>
      i >= HOURS - 2 ? 0 : null,
    ),
  });
  assert.equal(noLoadedMacs(viewOf([two]), two), false); // 2 hours: too few to say
  const counted = model({ ...none, method: lastHours(30, 'loaded') });
  assert.equal(noLoadedMacs(viewOf([counted]), counted), false);
  assert.equal(noLoadedMacs(share0, { ...zero, fits: false }), false);
  // The model this Mac serves now: its figures leave this Mac out, so never "none have it
  // loaded"; the normal figures show (one model, or one of a set; an older backend: as before).
  assert.equal(noLoadedMacs({ ...share0, currentModel: zero.id }, zero), false);
  assert.equal(
    noLoadedMacs({ ...share0, currentModels: ['gpt-oss-20b', zero.id] }, zero),
    false,
  );
  assert.equal(
    noLoadedMacs({ ...share0, currentModels: ['gpt-oss-20b'] }, zero),
    true,
  );
  assert.equal(noLoadedMacs({ ...share0, currentModels: 'x' }, zero), true);
  assert.equal(
    noLoadedMacs({ ...viewOf([none]), currentModel: none.id }, none),
    false,
  );
});

test('a switch figure is discounted by the class’s loaded share; unknown stays unknown', () => {
  const v = viewOf([], {
    loaded: { firstHour: null, share: { 'M5 Pro|48': 0.49 } },
  });
  assert.equal(loadedShareFor(v, 'M5 Pro|48'), 0.49);
  assert.equal(loadedShareFor(v, 'M5 Pro|64'), null);
  assert.equal(loadedShareFor(null, 'M5 Pro|48'), null);
  near(discountByLoadedShare(0.2, loadedShareFor(v, 'M5 Pro|48')), 0.098);
  assert.equal(discountByLoadedShare(0.2, 0), 0);
  for (const [usd, share] of [
    [null, 0.5],
    [0.2, null],
    [0.2, 1.5],
    [-1, 0.5],
    [NaN, 0.5],
  ])
    assert.equal(discountByLoadedShare(usd, share), null);
});

test('pair line: the picker says what Macs like yours earned running that many models', () => {
  const rows = [
    mrow({
      gemma: false,
      count: '2',
      usdH: 0.0147,
      topModel: QWEN38,
      topModelShare: 0.86,
      paid: 0.7,
    }),
    mrow({
      gemma: true,
      count: 'all',
      usdH: 0.0137,
      topModel: GEMMA,
      topModelShare: 0.3,
      paid: 0.8,
    }),
    mrow({
      gemma: false,
      count: '3+',
      usdH: 0.2,
      topModel: null,
      topModelShare: null,
      paid: 0,
    }),
  ];
  const mk = (alone) => ({
    status: 'ok',
    start: 0,
    models: [{ id: QWEN38, usdH: alone }],
    multi: readViewMulti({ cell: 'M1 Max|64', rows, own: null }),
  });
  const plain = (v) => `$${v.toFixed(3)}`;
  const v = mk([0.024, 0.024, null]);
  // Without Gemma, two models: against the top model alone, to the nearest 5%.
  assert.equal(
    pairLine(v, [QWEN38, 'x'], name, plain),
    'Macs like yours running two models (without Gemma) earned about 60% as much per hour as Macs running Qwen3.8 27B alone: $0.015/h against $0.024/h.',
  );
  // Gemma in the set, top model under half the pay: only the row's own figure.
  assert.equal(
    pairLine(v, [GEMMA, QWEN38], name, plain),
    'Macs like yours running several models (with Gemma) earned about $0.014/h each.',
  );
  // A group that never earned says so; fewer than two ticked, no data or an older file: nothing.
  assert.equal(
    pairLine(v, [QWEN38, 'a', 'b'], name, plain),
    'Macs like yours running three or more models (without Gemma) had no paid work recently.',
  );
  assert.equal(pairLine(v, [QWEN38], name, plain), null);
  assert.equal(pairLine(null, [QWEN38, 'x'], name, plain), null);
  assert.equal(
    pairLine({ ...v, status: 'waiting' }, [QWEN38, 'x'], name, plain),
    null,
  );
  assert.equal(
    pairLine({ ...v, multi: null }, [QWEN38, 'x'], name, plain),
    null,
  );
  // No single-model figure for the top model: the row's own.
  assert.equal(
    pairLine({ ...v, models: [] }, [QWEN38, 'x'], name, plain),
    'Macs like yours running two models (without Gemma) earned about $0.015/h each.',
  );
});

// Pay changed at the file's epoch (the site's PAY_EPOCH: Darkbloom stopped the tiny-request
// flood): every average, typical day and usual level starts at the first whole hour after it.
test('a pay epoch inside the 7 days cuts the averages and the typical day at it', () => {
  const EPOCH = at(120) + 1800; // half past slot 120: the first whole hour is slot 121
  const usdH = empty(),
    zero = empty(),
    pressure = empty();
  for (let i = 0; i < 168; i++) {
    usdH[i] = i < 121 ? 0.2 : 0.02; // the old pay, then a tenth of it
    zero[i] = i < 121 ? 0.1 : 0.5;
    pressure[i] = i < 121 ? 4 : 1;
  }
  const m = model({ usdH, zero, pressure, pressureNow: 1 });
  const before = payEstimate(m, START, NOW);
  near(before.average, (121 * 0.2 + 47 * 0.02) / 168);
  assert.equal(before.since, null);
  const cut = payEstimate(m, START, NOW, undefined, EPOCH);
  near(cut.average, 0.02);
  assert.equal(cut.hours, 47);
  assert.equal(cut.since, at(121));
  near(zeroShare(START, zero, NOW, undefined, EPOCH).average, 0.5);
  assert.equal(zeroShare(START, zero, NOW, undefined, EPOCH).since, at(121));
  // 47 hours is under 3 days: no hour of day has a typical value, instead of the old pay's.
  const day = typicalDay(START, usdH, NOW, utcHour, undefined, EPOCH);
  assert.ok(day.every((h) => h.median === null));
  assert.ok(
    typicalDay(START, usdH, NOW, utcHour).some((h) => h.median !== null),
  );
  const last = lastDay(START, usdH, NOW, utcHour, EPOCH);
  assert.ok(last.every((p) => p.band === null));
  // The empty band says why and when it fills in; no line when the epoch did not cut the window.
  assert.equal(
    typicalNote(last, NOW, EPOCH),
    `Typical day fills in by ${sinceDay(at(121) + 3 * 86400)}: it uses only pay since ${sinceDay(at(121))}.`,
  );
  assert.match(
    typicalNote(last, at(121) + 4 * 86400, EPOCH),
    /^Typical day needs 3 days of pay for each hour since /,
  );
  assert.equal(typicalNote(last, NOW), null);
  assert.equal(
    typicalNote(lastDay(START, usdH, NOW, utcHour), NOW, EPOCH - 30 * 86400),
    null,
  );
  // The usual demand for this hour has no 3 days behind it either: no spike called against the old.
  const d = demandNow(m, START, NOW, utcHour, undefined, EPOCH);
  assert.equal(d.usual, null);
  assert.equal(d.spike, false);
  assert.equal(demandNow(m, START, NOW, utcHour).usual, 4);
  // An epoch older than the 7 days changes nothing; a missing or invalid one neither.
  const old = START - 30 * 86400;
  assert.equal(payEstimate(m, START, NOW, undefined, old).since, null);
  near(payEstimate(m, START, NOW, undefined, old).average, before.average);
  for (const none of [null, undefined, Number.NaN])
    near(payEstimate(m, START, NOW, undefined, none).average, before.average);
});
