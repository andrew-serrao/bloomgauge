import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './pay-zone-table' || specifier === './similar-class'
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  barPosition,
  classRow,
  classPayAt,
  curvePay,
  estimateNow,
  estimateText,
  latest,
  lowPay,
  referenceTypical,
  stableZone,
  ownZones,
  pressureText,
  readZonesView,
  recentRatio,
  recentRatioText,
  rowEstimate,
  scaleEstimate,
  estimateScale,
  readWaves,
  tableZones,
  thresholdText,
  usualAtHour,
  managerStatus,
  verdict,
  zoneAt,
  zoneChipText,
  rankCandidates,
  compareRows,
  topRows,
  TOP_ROWS,
  RANK_HOLD_MS,
  zoneSegments,
  zonesFor,
  shortKey,
  unsureLowPay,
  THIN_HOURS,
  readLiveZones,
  chipRows,
  chipNote,
  chipName,
  CHIP_LABEL,
  zoneGaps,
  NO_ROW_TEXT,
  zoneTable,
  zoneRow,
  zoneThreshold,
  sourceText,
  classPeriodNote,
  classMethodNote,
  zonesMethod,
  startingNote,
  startingZones,
  LIVE_TYPICAL_MIN_WINDOWS,
  cardYardstick,
  readPayLevels,
  viewYardstick,
  yardstickContext,
  yardstickLevels,
  yardstickNote,
  yardstickText,
  DEFAULT_STEPS,
  MAC_REFERENCE_MIN_HOURS,
} = await import('./pay-zones.ts');
const { PAY_ZONE_TABLE, PAY_ZONE_TABLE_RANGE } =
  await import('./pay-zone-table.ts');
// The Sep 30-Oct 8 table as a fixture: its M5 Pro/Max rows are the examples below. Since Sep
// 30-Oct 16 the real table has no M5 Pro/Max model rows (only the day since Darkbloom 0.9.22).
const OCT8 = JSON.parse(
  fs.readFileSync(
    new URL(
      '../native/pay_zone_table_sep30_oct8_fixture.json',
      import.meta.url,
    ),
  ),
).classes;
const { row: tableRow, threshold } =
  await import('../tools/pay-zone-table.mjs');

const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN35 = 'qwen3.5-35b-a3b';
const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const GPT = 'gpt-oss-20b';
const QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';
// Andrew's Mac, Oct 1 (pay_calibration R3 via collector.pay_curves, read-only).
const curves = {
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
    [QWEN35]: {
      level: 0.111454,
      exponent: 0.5925,
      factor: 0.5335,
      hours: 19.5,
      periods: 41,
      minPressure: 0.04,
      maxPressure: 3.56,
    },
    [QWEN38]: {
      level: 0.031735,
      exponent: 0.7667,
      factor: 0.3946,
      hours: 18.6,
      periods: 43,
      minPressure: 0.1,
      maxPressure: 2.01,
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
    [QWEN36]: {
      level: 0.064522,
      exponent: 0.6368,
      factor: 0.6418,
      hours: 2.2,
      periods: 5,
      minPressure: 0.09,
      maxPressure: 0.26,
    },
  },
};
const TYPICAL = 0.097; // the Manager's home: gemma, $ per ready hour over 30 days
// Andrew's class on the Sep 30-Oct 8 table (OCT8): the M5 Pro 48 GB rows these examples read.
const context = { curves, typical: TYPICAL, cell: 'M5 Pro|48', table: OCT8 };

test('own zones invert this Mac’s calibrated curve at 0.5x, 1x and 2x the home’s typical pay', () => {
  const z = ownZones(curves.models[GEMMA], curves, TYPICAL);
  assert.equal(z.source, 'own');
  assert.ok(Math.abs(z.good - 0.426) < 0.005, String(z.good));
  assert.ok(Math.abs(z.fair - 0.14) < 0.005, String(z.fair));
  assert.ok(Math.abs(z.great - 1.255) < 0.01, String(z.great));
  for (const [k, p] of [
    [0.5, z.fair],
    [1, z.good],
    [2, z.great],
  ])
    assert.ok(
      Math.abs(curvePay(curves.models[GEMMA], curves, p) - k * TYPICAL) < 1e-6,
    );
  assert.equal(z.top, 2.25);
});

test('a curve that never reaches a level within the data has no zone for it', () => {
  const q = ownZones(curves.models[QWEN35], curves, TYPICAL);
  assert.ok(Math.abs(q.good - 0.78) < 0.01, String(q.good));
  assert.equal(q.great, null); // 2x would need more than the curve's saturation
  const big = ownZones(curves.models[QWEN38], curves, TYPICAL);
  assert.equal(big.good, null);
  assert.ok(big.fair > 1.5 && big.fair < 2.01, String(big.fair));
  const gpt = ownZones(curves.models[GPT], curves, TYPICAL);
  assert.deepEqual([gpt.fair, gpt.good, gpt.great], [null, null, null]);
  assert.equal(thresholdText(gpt), 'low pay at any load seen (up to 2.2)');
  assert.equal(thresholdText(big), 'fair from 1.7, never good so far');
});

test('the row’s $/h comes from the same calibrated curve, at the demand this Mac would see', () => {
  const curve = { ...curves.models[QWEN36], periods: 30 }; // as if it had enough history
  const own = ownZones(curve, curves, TYPICAL);
  assert.equal(own.source, 'own');
  const reading = { pressure: 0.12, load: 25.8, warm: 215 };
  // Not serving it: load / (warm + 1), what the Manager's lanes read for a model it isn't on.
  const joining = estimateNow(own, curve, curves, {
    ...reading,
    serving: false,
  });
  assert.ok(Math.abs(joining - curvePay(curve, curves, 25.8 / 216)) < 1e-12);
  // Serving it: the pressure per warm Mac, which already counts this Mac.
  const serving = estimateNow(own, curve, curves, {
    ...reading,
    serving: true,
  });
  assert.ok(Math.abs(serving - curvePay(curve, curves, 0.12)) < 1e-12);
  assert.ok(joining < serving);
  // Few warm Macs: joining one matters, so it is not just the pressure shown.
  const thin = { serving: false, pressure: 1, load: 3, warm: 3 };
  assert.ok(
    Math.abs(
      estimateNow(own, curve, curves, thin) - curvePay(curve, curves, 0.75),
    ) < 1e-12,
  );
  // No curve, no calibration or no reading: nothing, never a made-up figure.
  const idle = { ...reading, serving: false };
  assert.equal(estimateNow(own, undefined, curves, idle), null);
  assert.equal(estimateNow(own, curve, null, idle), null);
  assert.equal(estimateNow(own, curve, curves, null), null);
  assert.equal(
    estimateNow(own, curve, curves, {
      serving: false,
      pressure: 0.1,
      load: null,
      warm: 5,
    }),
    null,
  );
  assert.equal(
    estimateNow(own, curve, curves, {
      serving: true,
      pressure: null,
      load: 1,
      warm: 5,
    }),
    null,
  );
  // Zones from the class table have no own-curve figure: it could contradict them.
  const table = tableZones(QWEN36, 'M5 Pro|48', OCT8);
  assert.equal(table.source, 'class');
  assert.equal(estimateNow(table, curve, curves, idle), null);
  // It agrees with the zones: at a zone's threshold the estimate is that multiple of typical.
  const z = ownZones(curves.models[GEMMA], curves, TYPICAL);
  const at = estimateNow(z, curves.models[GEMMA], curves, {
    serving: true,
    pressure: z.good,
    load: 0,
    warm: 0,
  });
  assert.ok(Math.abs(at - TYPICAL) < 1e-6);
});

test('table zones show what Macs like this one earned in the pressure bin, else nothing', () => {
  // Strategy Lab, M5 Pro 48 GB, qwen3.6 (loaded Macs only, Sep 30-Oct 8 fixture): 0.1-0.25 ->
  // $0.049, 0.25-0.5 -> $0.097; 0.5+ under 12 windows.
  const q = tableZones(QWEN36, 'M5 Pro|48', OCT8);
  const at = (z, p) => classPayAt(QWEN36, z, p, OCT8);
  assert.equal(at(q, 0.12), 0.04925);
  assert.equal(at(q, 0.1), 0.04925); // a bin starts at its lower edge
  assert.equal(at(q, 0.0999), 0.02164);
  assert.equal(at(q, 0.25), 0.09726);
  assert.equal(at(q, 0.6), null); // too few windows: no figure
  assert.equal(at(q, 7), null);
  assert.equal(at(q, null), null);
  assert.equal(at(q, -1), null);
  // Not from the table (own zones, generic, none) or a model the class has no row for.
  const own = ownZones(curves.models[GEMMA], curves, TYPICAL);
  assert.equal(classPayAt(GEMMA, own, 0.3), null);
  assert.equal(
    classPayAt('unknown', tableZones('unknown', 'M5 Pro|48'), 0.3),
    null,
  );
  assert.equal(classPayAt(QWEN36, q, 0.3, {}), null);
  // The class's own gemma reaches its typical pay from 0.25: the bins agree with the zones.
  const g = tableZones(GEMMA, 'M5 Pro|48', OCT8);
  assert.ok(classPayAt(GEMMA, g, 0.3, OCT8) >= OCT8['M5 Pro|48'].typical);
  assert.ok(classPayAt(GEMMA, g, 0.05, OCT8) < OCT8['M5 Pro|48'].typical / 2);
  // The row picks one basis and labels it.
  const reading = { serving: false, pressure: 0.12, load: 25.8, warm: 215 };
  const fromTable = rowEstimate(
    QWEN36,
    q,
    curves.models[QWEN36],
    curves,
    reading,
    OCT8,
  );
  assert.deepEqual(fromTable, {
    usd: 0.04925,
    basis: 'class',
    cell: 'M5 Pro|48',
  });
  assert.equal(
    estimateText(
      fromTable,
      (v) => `$${v}`,
      (c) => c,
    ),
    'Macs like yours: about $0.04925/h at this load',
  );
  const near = tableZones(QWEN36, 'M5 Pro|56', OCT8);
  assert.deepEqual(
    [near.source, near.cell, near.for],
    ['similar', 'M5 Pro|64', 'M5 Pro|56'],
  );
  const similar = rowEstimate(QWEN36, near, undefined, curves, reading, OCT8);
  assert.equal(similar.basis, 'similar');
  assert.equal(
    estimateText(
      similar,
      (v) => `$${v.toFixed(3)}`,
      (c) => c.replace('|', ' · '),
    ),
    `estimated from M5 Pro · 64 Macs: about $${(similar.usd * 0.6).toFixed(3)}–${(similar.usd * 1.7).toFixed(3)}/h at this load`,
  );
  // A stand-in of another chip: its bin's $/h scaled by memory bandwidth (M4 Pro 273 / M5 Pro 307).
  const m4 = tableZones(QWEN36, 'M4 Pro|64', {
    'M5 Pro|64': OCT8['M5 Pro|64'],
  });
  assert.deepEqual(
    [m4.source, m4.cell, m4.for],
    ['similar', 'M5 Pro|64', 'M4 Pro|64'],
  );
  const scaled = rowEstimate(QWEN36, m4, undefined, curves, reading, {
    'M5 Pro|64': OCT8['M5 Pro|64'],
  });
  assert.ok(Math.abs(scaled.usd - (similar.usd * 273) / 307) < 1e-9);
  const mine = rowEstimate(GEMMA, own, curves.models[GEMMA], curves, reading);
  assert.equal(mine.basis, 'own');
  assert.equal(
    estimateText(
      mine,
      (v) => `$${v.toFixed(3)}`,
      (c) => c,
    ),
    `about $${mine.usd.toFixed(3)}/h at this load`,
  );
  // No bin figure and no own curve: no estimate (the row says where its zones come from).
  assert.equal(
    rowEstimate(
      QWEN36,
      q,
      curves.models[QWEN36],
      curves,
      { ...reading, pressure: 0.6 },
      OCT8,
    ),
    null,
  );
});

test('a model with no zone to reach reads "Low pay", not "Quiet"', () => {
  const gpt = ownZones(curves.models[GPT], curves, TYPICAL);
  assert.equal(lowPay(gpt), true);
  assert.equal(zoneChipText('quiet', gpt), 'Low pay');
  const big = ownZones(curves.models[QWEN38], curves, TYPICAL); // fair only, never good
  assert.equal(lowPay(big), false);
  assert.equal(zoneChipText('quiet', big), 'Quiet');
  const gemma = ownZones(curves.models[GEMMA], curves, TYPICAL);
  assert.equal(zoneChipText('quiet', gemma), 'Quiet');
  assert.equal(zoneChipText('fair', gemma), 'Fair');
  assert.equal(zoneChipText('great', gemma), 'Great');
  // Steady and no-data rows keep their own wording.
  const ultra = tableZones(GEMMA, 'M3 Ultra|256');
  assert.equal(zoneChipText('steady', ultra), 'Steady');
  assert.equal(lowPay(tableZones('unknown-model', 'M5 Pro|48')), false);
});

test('thin data or this Mac’s own pay: "Not enough data", not "Low pay" (Andrew, Oct 13)', () => {
  assert.equal(THIN_HOURS, 30);
  const low = {
    kind: 'zones',
    fair: null,
    good: null,
    great: null,
    top: 0.5,
    source: 'class',
    cell: 'M5 Pro|48',
  };
  // Enough hours and no own pay on the model: still low pay.
  const solid = unsureLowPay(
    { ...low, hours: 179 },
    undefined,
    curves,
    TYPICAL,
  );
  assert.equal(solid.unsure, undefined);
  assert.equal(zoneChipText('quiet', solid), 'Low pay');
  assert.match(thresholdText(solid), /^low pay at any load seen/);
  // Under 30 hours of data: not enough to say.
  const thin = unsureLowPay(
    { ...low, hours: 24.5 },
    undefined,
    curves,
    TYPICAL,
  );
  assert.equal(thin.unsure, 'thin');
  assert.equal(lowPay(thin), false);
  assert.equal(zoneChipText('quiet', thin), 'Not enough data');
  assert.equal(thresholdText(thin), 'not enough data yet');
  // Hours unknown (an older file): as before.
  assert.equal(unsureLowPay(low, undefined, curves, TYPICAL).unsure, undefined);
  // This Mac earned at least Fair on it (its own curve at the highest Load it ran at).
  const mine = {
    level: 0.12,
    exponent: 0.6,
    factor: 1,
    hours: 3,
    periods: 6,
    minPressure: 0.1,
    maxPressure: 0.8,
  };
  assert.ok(curvePay(mine, curves, 0.8) >= 0.5 * TYPICAL);
  const own = unsureLowPay({ ...low, hours: 179 }, mine, curves, TYPICAL);
  assert.equal(own.unsure, 'own');
  assert.equal(zoneChipText('quiet', own), 'Not enough data');
  assert.equal(thresholdText(own), 'paid fair or better on this Mac');
  // ... but not when it ran it only at loads where it paid little (Oct 1 qwen3.6, top 0.26).
  assert.equal(
    unsureLowPay({ ...low, hours: 179 }, curves.models[QWEN36], curves, TYPICAL)
      .unsure,
    undefined,
  );
  // No own half-hours: the curve is a prior, not evidence.
  assert.equal(
    unsureLowPay(
      { ...low, hours: 179 },
      { ...mine, periods: 0 },
      curves,
      TYPICAL,
    ).unsure,
    undefined,
  );
  // Own zones count their own curve's hours.
  const ownLow = { ...low, source: 'own', cell: null };
  assert.equal(
    unsureLowPay(ownLow, { ...curves.models[GPT], hours: 12 }, curves, 1)
      .unsure,
    'thin',
  );
  assert.equal(
    unsureLowPay(ownLow, curves.models[GPT], curves, 1).unsure,
    undefined,
  );
  // A starting estimate from few Macs.
  assert.equal(
    unsureLowPay(
      { ...low, source: 'starting', thin: true },
      undefined,
      null,
      TYPICAL,
    ).unsure,
    'thin',
  );
  // Zones that reach Fair are left alone.
  const fair = { ...low, fair: 0.25, hours: 2 };
  assert.equal(unsureLowPay(fair, mine, curves, TYPICAL), fair);
  // Through zonesFor: the Sep 30-Oct 8 M5 Max 48 GB qwen3.6 row stands on 24.5 hours.
  const z = zonesFor(QWEN36, {
    curves: null,
    typical: TYPICAL,
    cell: 'M5 Max|48',
    table: OCT8,
  });
  assert.deepEqual([z.source, z.hours, z.unsure], ['class', 24.5, 'thin']);
});

test('source order: own curve, then the class table, then generic, then none', () => {
  assert.equal(zonesFor(GEMMA, context).source, 'own');
  // Too few steady half-hours here: the M5 Pro 48 GB row (qwen3.6 good from 0.25 there).
  const q36 = zonesFor(QWEN36, context);
  assert.equal(q36.source, 'class');
  assert.deepEqual(
    [q36.fair, q36.good, q36.great, q36.top],
    [0.1, 0.25, null, 0.5],
  );
  // No typical (legacy strategy): the table row even for gemma.
  const g = zonesFor(GEMMA, { ...context, typical: null });
  assert.deepEqual([g.source, g.good, g.cell], ['class', 0.25, 'M5 Pro|48']);
  // A model the class row lacks: generic; nothing known: none.
  const q35 = zonesFor(QWEN35, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
  });
  // A model this class's row lacks: its stand-in's row for it (M5 Pro 64 GB has no Qwen3.5-9B row in
  // the Oct 25–Oct 26 table, M4 Pro 64 GB has), labelled per model; a model no row has: generic
  // (qwen3.5-35b since the Sep 30–Oct 8 table dropped M4 Pro 48 GB's thin row); nothing known: none.
  const q9 = zonesFor('Qwen3.5-9B', {
    curves: null,
    typical: null,
    cell: 'M5 Pro|64',
  });
  assert.deepEqual(
    [q9.source, q9.cell, q9.for],
    ['similar', 'M4 Pro|64', 'M5 Pro|64'],
  );
  assert.deepEqual([q35.source, q35.cell], ['generic', null]);
  const bonsai = zonesFor('ternary-bonsai-2-27b', context);
  assert.deepEqual([bonsai.source, bonsai.cell], ['similar', 'M4 Pro|48']);
  assert.equal(
    sourceText(bonsai, (c) => c),
    `M4 Pro|48 Macs (no public data yet for M5 Pro|48 Macs on this model), ${PAY_ZONE_TABLE_RANGE}`,
  );
  const nemotron = zonesFor('nvidia-nemotron-3.5-lightning', context);
  assert.deepEqual([nemotron.source, nemotron.kind], ['none', 'none']);
  assert.equal(
    thresholdText(zonesFor('mystery-model', context)),
    'not enough data to say what pays',
  );
});

test('a missing class uses its stand-in (lib/similar-class.ts), else generic', () => {
  assert.deepEqual(classRow('M5 Pro|48'), { cell: 'M5 Pro|48', exact: true });
  const near = (cell) => {
    const r = classRow(cell);
    return r && [r.cell, r.exact, r.standIn.step];
  };
  assert.deepEqual(near('M5 Max|96'), ['M5 Max|128', false, 2]);
  // Same tier and memory first, nearest generation: a new chip gets its predecessor's row.
  assert.deepEqual(near('M6 Pro|48'), ['M5 Pro|48', false, 1]);
  assert.deepEqual(near('M3 Max|64'), ['M4 Max|64', false, 1]); // never M1/M2 Max 64 here
  assert.deepEqual(near('M2 Max|96'), ['M2 Max|64', false, 2]);
  // Never <= 36 GB from >= 48 GB, never Ultra from non-Ultra, nothing for 24 GB Macs.
  assert.equal(classRow('M5 Max|36'), null);
  assert.equal(classRow('M5 Ultra|96'), null);
  assert.equal(classRow('M5 Pro|24'), null);
  assert.deepEqual(near('M5 Ultra|256'), ['M3 Ultra|256', false, 1]);
  assert.equal(tableZones(QWEN38, 'M5 Max|96', OCT8).source, 'similar');
  assert.equal(tableZones(QWEN38, 'M5 Max|96', OCT8).for, 'M5 Max|96');
  assert.equal(tableZones(QWEN38, 'M5 Max|96', OCT8).good, 0.25);
  // Qwen3.8 figures only from M5 to M5: an M6's stand-in row isn't used for it.
  assert.equal(tableZones(GEMMA, 'M6 Max|64', OCT8).cell, 'M5 Max|64');
  // Generic: Qwen3.8 only on M5; gpt-oss only on small Macs.
  assert.equal(tableZones(QWEN38, 'M6 Max|64', OCT8).kind, 'none');
  assert.equal(tableZones(QWEN38, 'M5 Ultra|256', OCT8).good, 0.5);
  assert.equal(tableZones(GPT, 'M3 Pro|36', OCT8).good, 0.25);
  assert.equal(tableZones(GPT, 'M6 Max|64', OCT8).kind, 'none');
});

test('gemma on Ultras is steady: no zones', () => {
  // The Sep 30–Oct 3 table's M3 Ultra 256 GB gemma row (0.95-1.05x typical in every bin). The
  // Sep 30–Oct 8 table had no steady row (its 0.75-1 bin paid 1.3x typical); Oct 1–Oct 20 it is
  // steady again.
  assert.equal(tableZones(GEMMA, 'M3 Ultra|256', OCT8).kind, 'zones');
  // The shipped Oct 25–Oct 26 table is the pay since Darkbloom stopped the tiny-request flood: the
  // Ultras' gemma pay is no longer flat across demand, so its row has zones.
  assert.equal(tableZones(GEMMA, 'M3 Ultra|256').kind, 'zones');
  const ultra = {
    'M3 Ultra|256': {
      typical: 0.183997,
      models: {
        gemma: {
          fair: 0,
          good: 0.5,
          great: null,
          top: 0.75,
          usd: [0.17531, 0.18714, 0.18041, 0.19283, null, null, null, null],
          steady: true,
        },
      },
    },
  };
  const z = tableZones(GEMMA, 'M3 Ultra|256', ultra);
  assert.equal(z.kind, 'steady');
  assert.equal(zoneAt(0.02, z), 'steady');
  assert.deepEqual(zoneSegments(z), []);
  assert.equal(PAY_ZONE_TABLE['M4 Pro|48'].models.gemma.steady, undefined);
});

test('zone classification', () => {
  const z = {
    kind: 'zones',
    fair: 0.14,
    good: 0.43,
    great: 1.25,
    top: 2.25,
    source: 'own',
    cell: null,
  };
  assert.deepEqual(
    [0, 0.1, 0.14, 0.3, 0.43, 1, 1.25, 3].map((p) => zoneAt(p, z)),
    ['quiet', 'quiet', 'fair', 'fair', 'good', 'good', 'great', 'great'],
  );
  assert.equal(zoneAt(null, z), null);
  assert.equal(zoneAt(Number.NaN, z), null);
  const never = { ...z, fair: null, good: null, great: null, top: 0.5 };
  assert.equal(zoneAt(0.4, never), 'quiet');
  assert.equal(zoneAt(0.9, never), null); // above the data: not "quiet" with confidence
  assert.equal(zoneAt(0.5, { ...z, kind: 'none' }), null);
  assert.deepEqual(zoneSegments(z), [
    { zone: 'quiet', from: 0, to: 0.14 },
    { zone: 'fair', from: 0.14, to: 0.43 },
    { zone: 'good', from: 0.43, to: 1.25 },
    { zone: 'great', from: 1.25, to: 2.25 },
  ]);
  // Nothing past the data.
  assert.deepEqual(zoneSegments({ ...z, great: 3 }).at(-1), {
    zone: 'good',
    from: 0.43,
    to: 2.25,
  });
});

test('the table generator keeps Strategy Lab’s rule: from the lowest bin that stays above', () => {
  const bins = [
    ['<0.1', 53, 0.012],
    ['0.1-0.25', 220, 0.036],
    ['0.25-0.5', 218, 0.084],
    ['0.5-0.75', 35, 0.101],
    ['0.75-1', 6, null],
    ['1-1.5', 1, null],
    ['1.5-2', 0, null],
    ['2+', 0, null],
  ];
  assert.equal(threshold(bins, 0.057, 1), 0.25);
  assert.equal(threshold(bins, 0.057, 0.5), 0.1);
  assert.equal(threshold(bins, 0.057, 2), null);
  // A dip at a higher bin pushes the threshold up.
  const dip = bins.map((b) => (b[0] === '0.25-0.5' ? [b[0], b[1], 0.05] : b));
  assert.equal(threshold(dip, 0.057, 1), 0.5);
  assert.deepEqual(
    tableRow({ bins, good_from: 0.25, great_from: null }, 0.057),
    {
      fair: 0.1,
      good: 0.25,
      great: null,
      top: 0.75,
      usd: [0.012, 0.036, 0.084, 0.101, null, null, null, null],
      hours: 88.8,
    },
  );
  // Every bin near typical: steady.
  const flat = bins.map((b) => [b[0], b[1], b[2] == null ? null : 0.057]);
  assert.equal(
    tableRow({ bins: flat, good_from: 0, great_from: null }, 0.057).steady,
    true,
  );
});

const zz = {
  kind: 'zones',
  fair: 0.14,
  good: 0.31,
  great: 0.93,
  top: 2.25,
  source: 'own',
  cell: null,
};
const walk = (values, start = 1000) =>
  values.map((pressure, i) => ({ at: start + i * 240, pressure }));

test('time in zone counts from the stable entry, through a better zone', () => {
  const pts = walk([0.2, 0.5, 0.6, 1.3, 0.7]);
  // 0.2 is fair; good from the 0.5 reading on (great at 1.3 counts as good or better).
  assert.deepEqual(stableZone(pts, zz, 240), { zone: 'good', minutes: 16 });
  assert.deepEqual(stableZone(pts.slice(0, 4), zz, 240), {
    zone: 'great',
    minutes: 4,
  });
  // A missing reading starts over.
  assert.deepEqual(
    stableZone([...pts, { at: 2200, pressure: null }], zz, 240),
    { zone: null, minutes: null },
  );
  assert.deepEqual(
    stableZone(
      [...pts, { at: 2200, pressure: null }, { at: 2440, pressure: 0.5 }],
      zz,
      240,
    ),
    { zone: 'good', minutes: 4 },
  );
});

test('hysteresis: enter at the threshold, leave only below 0.9x it', () => {
  // Andrew's Mac at 11:08: gemma around its 0.31 line.
  const pts = walk([0.2, 0.33, 0.3, 0.29, 0.32, 0.284]);
  assert.deepEqual(stableZone(pts, zz, 240), { zone: 'good', minutes: 20 });
  // Below 0.9 x 0.31 = 0.279 it leaves.
  assert.deepEqual(
    stableZone(walk([0.2, 0.33, 0.3, 0.27]), zz, 240).zone,
    'fair',
  );
  // Entering needs the threshold itself: 0.30 from fair stays fair.
  assert.equal(stableZone(walk([0.2, 0.3, 0.305]), zz, 240).zone, 'fair');
  // Falling from great holds each zone in turn: 0.85 is good (>= 0.9 x 0.93), not fair.
  assert.equal(stableZone(walk([1.0, 0.85]), zz, 240).zone, 'great');
  assert.equal(stableZone(walk([1.0, 0.8]), zz, 240).zone, 'good');
  assert.equal(stableZone(walk([1.0, 0.25]), zz, 240).zone, 'fair');
  assert.equal(stableZone(walk([1.0, 0.1]), zz, 240).zone, 'quiet');
  // Good again after leaving: the clock restarts at the new entry.
  assert.deepEqual(stableZone(walk([0.4, 0.2, 0.2, 0.4, 0.4]), zz, 240), {
    zone: 'good',
    minutes: 8,
  });
  // Steady models have no zones to flip between.
  assert.deepEqual(stableZone(pts, { ...zz, kind: 'steady' }, 240), {
    zone: 'steady',
    minutes: null,
  });
});

test('typical: this Mac’s own gemma median once it has 24 hours, else its class', () => {
  const own = { hours: 60, usdPerHour: 0.0845, p25: 0.033, p75: 0.116 };
  assert.deepEqual(
    referenceTypical({ reference: own, cell: 'M5 Pro|48', managerBar: 0.08 }),
    { usdPerHour: 0.0845, basis: 'own', p25: 0.033, p75: 0.116 },
  );
  // Too few hours (or no reading): the class's typical gemma, never the Manager's bar.
  const thin = { hours: 12, usdPerHour: null, p25: null, p75: null };
  for (const reference of [thin, null])
    assert.deepEqual(
      referenceTypical({ reference, cell: 'M5 Pro|48', managerBar: 0.08 }),
      {
        usdPerHour: PAY_ZONE_TABLE['M5 Pro|48'].typical,
        basis: 'class',
        p25: null,
        p75: null,
      },
    );
  // A missing class uses its stand-in's (lib/similar-class.ts); a 24 GB Mac has none.
  assert.equal(
    referenceTypical({ reference: thin, cell: 'M5 Max|96', managerBar: null })
      .usdPerHour,
    PAY_ZONE_TABLE['M5 Max|128'].typical,
  );
  assert.equal(
    referenceTypical({ reference: thin, cell: 'M9 Pro|48', managerBar: 0.08 })
      .usdPerHour,
    PAY_ZONE_TABLE['M5 Pro|48'].typical,
  );
  assert.equal(
    referenceTypical({ reference: thin, cell: 'M9 Pro|24', managerBar: 0.08 })
      .basis,
    null,
  );
  // Only a backend too old to send the reference falls back to the Manager's bar.
  assert.deepEqual(
    referenceTypical({
      reference: undefined,
      cell: 'M5 Pro|48',
      managerBar: 0.08,
    }),
    { usdPerHour: 0.08, basis: 'manager', p25: null, p75: null },
  );
  // Own history moves the own-curve zones: gemma good from ~0.33 at $0.0845.
  const z = zonesFor(GEMMA, { curves, typical: 0.0845, cell: 'M5 Pro|48' });
  assert.ok(Math.abs(z.good - 0.335) < 0.01, String(z.good));
});

test('usual level is the median at this local hour, ignoring the last hour', () => {
  const now = new Date(2026, 9, 1, 14, 30).getTime() / 1000;
  const pts = [];
  for (let d = 1; d <= 7; d++)
    for (const h of [13, 14, 15])
      pts.push({
        at: now - d * 86400 + (h - 14) * 3600,
        pressure: h === 14 ? d / 10 : 9,
      });
  pts.push({ at: now - 600, pressure: 50 });
  assert.equal(usualAtHour(pts, now), 0.4);
  assert.equal(usualAtHour(pts.slice(0, 4), now), null);
});

test('latest averages the last ten minutes', () => {
  const pts = [0, 1, 2, 3, 4].map((i) => ({
    at: i * 240,
    pressure: i / 10,
    load: i * 10,
    warm: 100,
  }));
  assert.deepEqual(latest(pts), {
    at: 960,
    pressure: 0.3,
    load: 30,
    warm: 100,
  });
  assert.equal(latest([]), null);
});

test('bar scale and numbers', () => {
  assert.equal(barPosition(0), 0);
  assert.equal(barPosition(4), 1);
  assert.equal(barPosition(10), 1);
  assert.ok(barPosition(0.25) > 0.3 && barPosition(0.25) < 0.4);
  assert.ok(barPosition(1) > 0.6 && barPosition(1) < 0.7);
  assert.deepEqual([0.4257, 0.5, 0.25, 1.84, 0.031, 2].map(pressureText), [
    '0.43',
    '0.5',
    '0.25',
    '1.8',
    '0.03',
    '2',
  ]);
});

const label = (m) =>
  ({
    [GEMMA]: 'Gemma 4 26B',
    [QWEN35]: 'Qwen3.5 35B A3B',
    [QWEN36]: 'Qwen3.6 35B',
    [GPT]: 'GPT-OSS 20B',
  })[m] ?? m;
const zones = (good, extra = {}) => ({
  kind: 'zones',
  fair: good / 2,
  good,
  great: good * 3,
  top: 2,
  source: 'own',
  cell: null,
  ...extra,
});
const row = (model, role, pressure, good, extra = {}) => {
  const z = zones(good, extra.zones);
  return {
    model,
    role,
    zones: z,
    pressure,
    zone: zoneAt(pressure, z),
    minutes: null,
    ...extra,
  };
};
const holding = {
  active: true,
  homeModel: GEMMA,
  excursionTarget: null,
  proposalTarget: null,
  arming: null,
};

test('verdict: the serving model in its good zone', () => {
  assert.equal(
    verdict(
      [
        row(GEMMA, 'serving', 0.62, 0.43, { minutes: 40 }),
        row(GPT, 'busy', 0.2, 1),
      ],
      holding,
      label,
    ),
    'Gemma 4 26B is in its good zone: Load 0.62 (good from 0.43), for 40 min.',
  );
});

test('verdict: quiet everywhere, home still the best place to be', () => {
  const rows = [row(GEMMA, 'serving', 0.05, 0.43), row(GPT, 'busy', 0.1, 1)];
  assert.equal(
    verdict(rows, holding, label),
    'Quiet for every model right now; Gemma 4 26B is still the best place to be.',
  );
  assert.equal(verdict(rows, null, label), 'Quiet for every model right now.');
});

test('verdict: what the Manager is doing comes first', () => {
  const rows = [
    row(GEMMA, 'serving', 0.3, 0.43),
    row(QWEN35, 'target', 1.8, 1.2),
  ];
  assert.equal(
    verdict(
      rows,
      { ...holding, arming: { model: QWEN35, checks: 1, needed: 2 } },
      label,
    ),
    'Qwen3.5 35B A3B is in its good zone: Load 1.8 (good from 1.2). The Manager is watching it (1 of 2 checks).',
  );
  assert.equal(
    verdict(rows, { ...holding, excursionTarget: QWEN35 }, label),
    'Qwen3.5 35B A3B is in its good zone: Load 1.8 (good from 1.2). The Manager is trying it while its load holds and goes back to Gemma 4 26B when it fades.',
  );
});

test('managerStatus: the one line the Model demand card keeps in words', () => {
  const rows = [
    row(GEMMA, 'serving', 0.3, 0.43),
    row(QWEN35, 'target', 1.8, 1.2),
  ];
  const { active: _active, ...manager } = holding;
  assert.equal(managerStatus(rows, manager, label), null);
  assert.deepEqual(
    managerStatus(rows, { ...manager, excursionTarget: QWEN35 }, label),
    {
      lead: 'Trying Qwen3.5 35B A3B',
      rest: ' · back to Gemma 4 26B when it fades',
    },
  );
  assert.deepEqual(
    managerStatus(
      rows,
      { ...manager, arming: { model: QWEN35, checks: 5, needed: 2 } },
      label,
    ),
    { lead: 'Watching Qwen3.5 35B A3B', rest: ' · 2 of 2 checks' },
  );
  assert.deepEqual(
    managerStatus(rows, { ...manager, proposalTarget: QWEN35 }, label),
    { lead: 'Switching to Qwen3.5 35B A3B', rest: '' },
  );
  // A target the card has no row for is not named.
  assert.equal(
    managerStatus(rows, { ...manager, excursionTarget: GPT }, label),
    null,
  );
});

test('verdict: another model is busy and the Manager stays (never "you should switch")', () => {
  const rows = [
    row(GEMMA, 'serving', 0.3, 0.43),
    row(QWEN35, 'busy', 0.9, 0.78, { minutes: 12 }),
  ];
  const text = verdict(rows, holding, label);
  assert.equal(
    text,
    'Qwen3.5 35B A3B is in its good zone: Load 0.9 (good from 0.78), for 12 min. The Manager is staying on Gemma 4 26B for now.',
  );
  assert.doesNotMatch(text, /should|switch to/i);
  assert.match(
    verdict(rows, { ...holding, active: false }, label),
    /Automatic switching is off; this Mac stays on Gemma 4 26B\.$/,
  );
});

test('verdict: a model with no zone to reach has low pay, not "quiet"', () => {
  const lowPayRow = (role) => {
    const z = zones(1, { fair: null, good: null, great: null });
    return {
      model: GPT,
      role,
      zones: z,
      pressure: 0.65,
      zone: zoneAt(0.65, z),
      minutes: null,
    };
  };
  const rows = [
    lowPayRow('serving'),
    row(QWEN35, 'busy', 0.7, 1.2), // fair
  ];
  assert.equal(rows[0].zone, 'quiet');
  assert.equal(
    verdict(rows, holding, label),
    'GPT-OSS 20B has low pay at any load seen: Load 0.65. No other model is in its good zone.',
  );
  // A model that has zones but is below Fair still reads quiet.
  const below = [row(GEMMA, 'serving', 0.1, 0.43), rows[1]];
  assert.equal(
    verdict(below, holding, label),
    'Gemma 4 26B is quiet: Load 0.1 (good from 0.43). No other model is in its good zone.',
  );
  // Everything quiet stays a statement about demand.
  assert.match(
    verdict([lowPayRow('serving')], holding, label),
    /^Quiet for every model right now/,
  );
});

test('verdict: fair serving model, steady and no-data cases', () => {
  assert.equal(
    verdict(
      [row(GEMMA, 'serving', 0.3, 0.43), row(GPT, 'busy', 0.6, 1)],
      holding,
      label,
    ),
    'Gemma 4 26B is fair: Load 0.3 (good from 0.43). No other model is in its good zone.',
  );
  const steady = {
    kind: 'steady',
    fair: 0,
    good: 0.25,
    great: null,
    top: 0.75,
    source: 'class',
    cell: 'M3 Ultra|256',
  };
  assert.match(
    verdict(
      [
        {
          model: GEMMA,
          role: 'serving',
          zones: steady,
          pressure: 0.1,
          zone: 'steady',
          minutes: null,
        },
      ],
      holding,
      label,
    ),
    /^Gemma 4 26B pays about the same at any load/,
  );
  const none = {
    kind: 'none',
    fair: null,
    good: null,
    great: null,
    top: null,
    source: 'none',
    cell: null,
  };
  assert.equal(
    verdict(
      [
        {
          model: 'x',
          role: 'serving',
          zones: none,
          pressure: 0.2,
          zone: null,
          minutes: null,
        },
      ],
      null,
      label,
    ),
    'Not enough data yet to say what pays on this Mac.',
  );
});

// The card's rows (Andrew, Oct 7): "the 3 that are the closest to 'great' and have the highest
// earning potential at any given moment".
const ranked = (model, usd, zone = 'quiet', requests = 10) => ({
  model,
  zone,
  estimate: usd == null ? null : { usd },
  requests,
});

test('candidates: every model with a reading that fits this Mac, the serving model always', () => {
  const load = new Map([
    [GEMMA, 120],
    [GPT, 110],
    ['big-model', 300],
    [QWEN36, 30],
    [QWEN35, 8],
  ]);
  assert.deepEqual(
    rankCandidates({
      serving: QWEN35,
      fits: new Set([GEMMA, GPT, QWEN36, 'no-reading']),
      load,
    }),
    [GEMMA, GPT, QWEN36, QWEN35],
  );
  // Not known yet (no Manager or curves read): any model with a reading counts.
  assert.deepEqual(
    rankCandidates({ serving: null, fits: new Set(), load }).length,
    5,
  );
});

test('verdict: “every model” and “no other model” are judged over all rows, not just the three shown', () => {
  // Nightly check Oct 8: 3 estimated rows that are quiet or fair (serving among them, fair), and a
  // 4th in its good zone with no estimate. topRows drops the 4th (no estimate ranks last), and the
  // sentence used to say "No other model is in its good zone" (or, all 3 quiet, "Quiet for every
  // model") without it.
  const card = (pressures) => {
    const rows = [
      {
        ...row(GEMMA, 'serving', pressures[0], 0.43),
        estimate: { usd: 0.06 },
        requests: 50,
      },
      {
        ...row(GPT, 'ranked', pressures[1], 1),
        estimate: { usd: 0.03 },
        requests: 40,
      },
      {
        ...row(QWEN35, 'ranked', pressures[2], 1),
        estimate: { usd: 0.02 },
        requests: 30,
      },
      { ...row(QWEN36, 'ranked', 0.6, 0.43), estimate: null, requests: 20 },
    ];
    assert.equal(rows[3].zone, 'good');
    const top = topRows(rows, { serving: GEMMA, hold: null, now: 0 });
    assert.deepEqual(
      top.rows.map((r) => r.model),
      [GEMMA, GPT, QWEN35],
    );
    return { shown: top.rows, all: rows };
  };
  // Serving fair, the others quiet.
  const fair = card([0.3, 0.1, 0.1]);
  assert.equal(fair.shown[0].zone, 'fair');
  assert.equal(
    verdict(fair.shown, null, label),
    'Gemma 4 26B is fair: Load 0.3 (good from 0.43). No other model is in its good zone.',
  );
  assert.equal(
    verdict(fair.shown, null, label, fair.all),
    'Gemma 4 26B is fair: Load 0.3 (good from 0.43).',
  );
  // All three shown quiet: not "Quiet for every model" while the 4th is good.
  const quiet = card([0.1, 0.1, 0.1]);
  assert.equal(
    verdict(quiet.shown, null, label),
    'Quiet for every model right now.',
  );
  assert.equal(
    verdict(quiet.shown, holding, label, quiet.all),
    'Gemma 4 26B is quiet: Load 0.1 (good from 0.43).',
  );
  // A steady serving model: no "no other model is in its good zone" either.
  const steady = {
    ...fair.shown[0],
    zone: 'steady',
    zones: { ...fair.shown[0].zones, kind: 'steady' },
  };
  assert.equal(
    verdict([steady, ...fair.shown.slice(1)], null, label, [
      steady,
      ...fair.all.slice(1),
    ]),
    'Gemma 4 26B pays about the same at any load on Macs like this one.',
  );
  // The 4th quiet too: the claims hold again, judged over all four.
  const allQuiet = card([0.1, 0.1, 0.1]).all.map((r) =>
    r.model === QWEN36 ? { ...r, pressure: 0.1, zone: 'quiet' } : r,
  );
  assert.equal(
    verdict(quiet.shown, null, label, allQuiet),
    'Quiet for every model right now.',
  );
  // The card passes every row it has.
  const glance = fs.readFileSync(
    new URL('../components/dashboard/demand-glance.tsx', import.meta.url),
    'utf8',
  );
  assert.match(glance, /label,\s*ranked\.all,\s*\)/);
});

test('top rows: the three with the most $/h at their Load now; no estimate always last', () => {
  assert.equal(TOP_ROWS, 3);
  const rows = [
    ranked(GPT, 0.031, 'quiet', 650),
    ranked(GEMMA, 0.105, 'good', 175),
    // Great zone and busy, but no usable estimate: never above a model with one.
    ranked('no-data', null, 'great', 900),
    ranked(QWEN35, 0.0095, 'quiet', 1),
    ranked(QWEN38, 0.021, 'quiet', 29),
    ranked('9b', 0.072, 'fair', 37),
  ];
  const { rows: top, serving } = topRows(rows, {
    serving: GEMMA,
    hold: null,
    now: 0,
  });
  assert.deepEqual(
    top.map((r) => r.model),
    [GEMMA, '9b', GPT],
  );
  assert.equal(serving, null); // serving is one of the three: it keeps its row
  // Fewer than three with an estimate: the rest by zone, then requests now.
  assert.deepEqual(
    topRows(
      [
        ranked('a', null, 'fair', 5),
        ranked('b', 0.01),
        ranked('c', null, 'fair', 50),
        ranked('d', null, 'great', 1),
      ],
      { serving: null, hold: null, now: 0 },
    ).rows.map((r) => r.model),
    ['b', 'd', 'c'],
  );
  // Ties on $/h: the higher zone first.
  assert.ok(
    compareRows(ranked('x', 0.05, 'good'), ranked('y', 0.05, 'fair')) < 0,
  );
  // A non-number estimate counts as none.
  assert.ok(
    compareRows(ranked('x', 0.001), {
      ...ranked('y', 0),
      estimate: { usd: NaN },
    }) < 0,
  );
});

test('top rows: the serving model outside the three is returned for its one line', () => {
  const rows = [
    ranked(QWEN35, 0.2, 'great'),
    ranked(QWEN36, 0.15, 'good'),
    ranked('9b', 0.12, 'good'),
    ranked(GEMMA, 0.04, 'fair'),
  ];
  const out = topRows(rows, { serving: GEMMA, hold: null, now: 0 });
  assert.deepEqual(
    out.rows.map((r) => r.model),
    [QWEN35, QWEN36, '9b'],
  );
  assert.equal(out.serving?.model, GEMMA);
  assert.equal(out.serving?.zone, 'fair');
  // Serving a model with no reading: no row to return (the card shows its name only).
  assert.equal(
    topRows(rows, { serving: 'elsewhere', hold: null, now: 0 }).serving,
    null,
  );
});

test('top rows: all of them on request, and a held top 3 does not stick when All is picked', () => {
  const rows = [
    ranked(QWEN35, 0.2, 'great'),
    ranked(QWEN36, 0.15, 'good'),
    ranked('9b', 0.12, 'good'),
    ranked(GEMMA, 0.04, 'fair'),
  ];
  const three = topRows(rows, { serving: GEMMA, hold: null, now: 0 });
  const every = topRows(rows, {
    serving: GEMMA,
    hold: three.hold,
    now: 1000,
    limit: rows.length,
  });
  assert.deepEqual(
    every.rows.map((r) => r.model),
    [QWEN35, QWEN36, '9b', GEMMA],
  );
  assert.equal(every.serving, null);
  const back = topRows(rows, { serving: GEMMA, hold: every.hold, now: 2000 });
  assert.equal(back.rows.length, 3);
});

test('top rows: the order holds for 5 minutes, unless a zone changes', () => {
  assert.equal(RANK_HOLD_MS, 300000);
  const first = topRows(
    [
      ranked(GEMMA, 0.1, 'good'),
      ranked('9b', 0.07, 'fair'),
      ranked(GPT, 0.03),
      ranked(QWEN38, 0.02),
    ],
    { serving: GEMMA, hold: null, now: 1000 },
  );
  assert.deepEqual(
    first.rows.map((r) => r.model),
    [GEMMA, '9b', GPT],
  );
  // A minute later Qwen 3.8 out-earns GPT-OSS and 9B overtakes Gemma, same zones: held.
  const moved = [
    ranked(GEMMA, 0.06, 'good'),
    ranked('9b', 0.075, 'fair'),
    ranked(GPT, 0.02),
    ranked(QWEN38, 0.04),
  ];
  const held = topRows(moved, {
    serving: GEMMA,
    hold: first.hold,
    now: 1000 + 60000,
  });
  assert.deepEqual(
    held.rows.map((r) => r.model),
    [GEMMA, '9b', GPT],
  );
  assert.equal(held.hold, first.hold);
  // The rows carry the new readings even while the order holds.
  assert.equal(held.rows[0].estimate.usd, 0.06);
  // Five minutes after the last ranking: ranked again.
  const later = topRows(moved, {
    serving: GEMMA,
    hold: held.hold,
    now: 1000 + RANK_HOLD_MS,
  });
  assert.deepEqual(
    later.rows.map((r) => r.model),
    ['9b', GEMMA, QWEN38],
  );
  assert.equal(later.hold.at, 1000 + RANK_HOLD_MS);
  // A zone change re-ranks at once: Qwen 3.8 goes Fair a minute in.
  const zoned = topRows([...moved.slice(0, 3), ranked(QWEN38, 0.04, 'fair')], {
    serving: GEMMA,
    hold: first.hold,
    now: 1000 + 60000,
  });
  assert.deepEqual(
    zoned.rows.map((r) => r.model),
    ['9b', GEMMA, QWEN38],
  );
  // So does an estimate arriving (the zones view read after the history) or a new model.
  const blind = topRows(
    [ranked(GPT, null, 'quiet', 650), ranked(GEMMA, null, 'good', 175)],
    { serving: GEMMA, hold: null, now: 0 },
  );
  assert.deepEqual(
    blind.rows.map((r) => r.model),
    [GEMMA, GPT],
  );
  assert.deepEqual(
    topRows(
      [
        ranked(GPT, 0.03, 'quiet', 650),
        ranked(GEMMA, 0.01, 'good', 175),
        ranked('9b', 0.07, 'fair'),
      ],
      { serving: GEMMA, hold: blind.hold, now: 1000 },
    ).rows.map((r) => r.model),
    ['9b', GPT, GEMMA],
  );
  // A switch re-ranks at once too (the serving model's estimate changes basis).
  assert.notEqual(
    topRows(moved, { serving: GPT, hold: first.hold, now: 1000 + 60000 }).hold,
    first.hold,
  );
});

test('verdict: leads with the top-ranked model in its good or great zone', () => {
  // Rows best first: Gemma (serving) out-earns a busier Qwen in its great zone.
  const gemmaFirst = [
    row(GEMMA, 'serving', 0.62, 0.43, { minutes: 40 }),
    row(QWEN35, 'ranked', 2, 0.5),
  ];
  assert.equal(gemmaFirst[1].zone, 'great');
  assert.equal(
    verdict(gemmaFirst, holding, label),
    'Gemma 4 26B is in its good zone: Load 0.62 (good from 0.43), for 40 min.',
  );
  // Qwen ranks first: it leads, and this Mac stays on Gemma.
  assert.equal(
    verdict([gemmaFirst[1], gemmaFirst[0]], holding, label),
    'Qwen3.5 35B A3B is in its great zone: Load 2 (good from 0.5). The Manager is staying on Gemma 4 26B for now.',
  );
  // The first good one in rank order, not the busiest: Qwen 3.6 (good) ranks above Qwen 3.5 (great).
  assert.match(
    verdict(
      [
        row(QWEN36, 'ranked', 0.5, 0.45),
        row(QWEN35, 'ranked', 2, 0.5),
        row(GEMMA, 'serving', 0.1, 0.43),
      ],
      holding,
      label,
    ),
    /^Qwen3\.6 35B is in its good zone/,
  );
});

test('the card ranks its rows and drops "fallback" and "for comparison"', () => {
  const card = fs.readFileSync(
    new URL('../components/dashboard/demand-glance.tsx', import.meta.url),
    'utf8',
  );
  assert.match(card, /rankCandidates\(\{ serving, fits, load \}\)/);
  // Held on the history's own clock, kept in state (no ref or Date.now in render).
  assert.match(
    card,
    /topRows\(all, \{\s*serving,\s*hold,\s*now: day\.data \? loadHistoryNow\(day\.data\) \* 1000 : 0,\s*limit: allRows \? all\.length : TOP_ROWS,\s*\}\)/,
  );
  assert.match(card, /if \(ranked\.hold !== hold\) setHold\(ranked\.hold\);/);
  assert.match(card, /Serving: <strong>\{servingLine\.name\}<\/strong>/);
  assert.doesNotMatch(
    card,
    /'for comparison'|fallback: 'fallback'|zoneRowModels/,
  );
  assert.match(card, /ranked: '',/);
});

test('zones view reader: new backend, and an older one that answers with the full response', () => {
  const manager = {
    strategy: 'manager',
    evidence: { cell: 'M5 Pro|48', rows: [] },
  };
  const v = readZonesView({
    at: 1,
    currentModel: GEMMA,
    manager,
    cell: 'M5 Pro|48',
    payCurves: { ...curves, models: { ...curves.models, bad: { level: 'x' } } },
  });
  assert.equal(v.cell, 'M5 Pro|48');
  assert.deepEqual(v.names, {});
  assert.equal(v.reference, undefined);
  assert.deepEqual(
    readZonesView({
      reference: { hours: 60, usdPerHour: 0.0845, p25: 0.033, p75: 0.116 },
    }).reference,
    { hours: 60, usdPerHour: 0.0845, p25: 0.033, p75: 0.116 },
  );
  assert.equal(readZonesView({ reference: null }).reference, null);
  assert.deepEqual(
    readZonesView({ names: { [QWEN38]: 'Qwen 3.8 27B', x: 5 } }).names,
    { [QWEN38]: 'Qwen 3.8 27B' },
  );
  assert.deepEqual(
    Object.keys(v.payCurves.models).sort(),
    Object.keys(curves.models).sort(),
  );
  const old = readZonesView({
    at: 1,
    currentModel: GEMMA,
    models: [{ id: QWEN38, name: 'Qwen 3.8 27B' }],
    demandAuto: { manager },
  });
  assert.equal(old.manager, manager);
  assert.deepEqual(old.names, { [QWEN38]: 'Qwen 3.8 27B' });
  assert.equal(old.cell, 'M5 Pro|48');
  assert.equal(old.payCurves, null);
  // The Manager's last-resort model (fallbackModel); demandAuto.fallback (before 58) is not read.
  assert.equal(v.fallbackModel, null);
  assert.equal(readZonesView({ fallbackModel: GPT }).fallbackModel, GPT);
  assert.equal(readZonesView({ fallbackModel: '' }).fallbackModel, null);
  assert.equal(readZonesView({ fallbackModel: 5 }).fallbackModel, null);
  assert.equal(
    readZonesView({ demandAuto: { fallback: { model: GPT } } }).fallbackModel,
    null,
  );
  assert.equal(old.fallbackModel, null);
  assert.throws(() => readZonesView(null));
});

// -- Class rows from the hosted network view (B44 metric 5, GET ...?view=zones classZones) -----

const QWEN359 = 'Qwen3.5-9B';
const bins = (...usd) =>
  usd.map((v) => (Array.isArray(v) ? v : v == null ? [0, null] : [40, v]));
const liveFixture = (over = {}) => ({
  generatedAt: 1_790_900_000,
  classes: {
    'M5 Pro|48': {
      // What the backend sends until the site publishes its ten-minute gemma median.
      typical: null,
      typicalWindows: 0,
      models: {
        // 7 usable bins vs the static row's 6: the network's row wins.
        [GPT]: bins(0.002, 0.005, 0.006, 0.006, 0.009, 0.012, 0.004, null),
        // no static row at all: any usable bin is more than none.
        [QWEN359]: bins(0.004, 0.02, 0.05, 0.07, null, null, null, null),
        // 2 usable bins (one has 11 windows) vs the static row's 3: the static row stays whole.
        [QWEN36]: bins(0.5, [11, 0.9], 0.5, null, null, null, null, null),
        // no list price: every bin null, so no row from the network.
        'unpriced-9b': bins(...Array(8).fill([60, null])),
      },
    },
    ...over,
  },
});

test('class zones read defensively: missing, partial or malformed parts are left out', () => {
  for (const odd of [null, undefined, 5, 'x', {}, { classes: [] }])
    assert.equal(readLiveZones(odd), null);
  const read = readLiveZones({
    generatedAt: 'soon',
    classes: {
      'M5 Pro|all': { typical: 0.1, typicalWindows: 999, models: {} },
      'not a class': { models: {} },
      'M5 Pro|64': 'x',
      'M5 Pro|48': {
        typical: -1,
        typicalWindows: 'many',
        models: {
          short: [[20, 0.1]],
          [GPT]: [
            [20, 0.1],
            'x',
            [-3, 0.2],
            [20, -0.5],
            [20],
            null,
            [12, 0.3],
            [0, null],
          ],
        },
      },
    },
  });
  assert.equal(read.generatedAt, null);
  assert.deepEqual(Object.keys(read.classes), ['M5 Pro|48']);
  const c = read.classes['M5 Pro|48'];
  assert.equal(c.typical, null);
  assert.equal(c.typicalWindows, 0);
  assert.deepEqual(Object.keys(c.models), [GPT]);
  assert.deepEqual(c.models[GPT], [
    [20, 0.1],
    [0, null],
    [0, null],
    [20, null],
    [20, null],
    [0, null],
    [12, 0.3],
    [0, null],
  ]);
  // The zones view hands it to the card; an older backend sends none.
  assert.equal(readZonesView({ at: 1 }).classZones, null);
  const sent = readZonesView({ at: 1, classZones: liveFixture() }).classZones;
  assert.equal(Object.keys(sent.classes['M5 Pro|48'].models).length, 4);
  assert.equal(sent.classes['M5 Pro|48'].typical, null);
});

test('the chip|all row is read apart (1.61 same-chip fallback) and never joins the memory sizes', () => {
  const sent = {
    ...liveFixture(),
    chip: {
      cell: 'M5 Pro|all',
      models: {
        [GPT]: bins(null, null, 0.015, 0.019, 0.02, 0.013, 0.014, 0.016),
        short: [[20, 0.1]],
      },
      methods: { [GPT]: 'loaded', ghost: 'loaded', [QWEN36]: 'x' },
    },
  };
  const read = readLiveZones(sent);
  assert.deepEqual(Object.keys(read.classes), ['M5 Pro|48']);
  assert.equal(read.chip.cell, 'M5 Pro|all');
  assert.deepEqual(Object.keys(read.chip.models), [GPT]);
  assert.deepEqual(read.chip.models[GPT][2], [40, 0.015]);
  assert.deepEqual(read.chip.models[GPT][0], [0, null]);
  assert.deepEqual(read.chip.methods, { [GPT]: 'loaded' });
  // The class rows the card uses are exactly as without it.
  assert.deepEqual(
    zoneTable(read)['M5 Pro|48'].models,
    zoneTable(readLiveZones(liveFixture()))['M5 Pro|48'].models,
  );
  assert.equal(zoneTable(read)['M5 Pro|all'], undefined);
  // Missing, another kind of class or malformed: no chip row, the rest read as before.
  for (const odd of [
    undefined,
    null,
    'x',
    { cell: 'M5 Pro|48', models: sent.chip.models },
    { cell: 'M5 Pro|all', models: {} },
    { cell: 'M5 Pro|all', models: { [GPT]: [[1, 2]] } },
    { cell: 'nonsense|all', models: sent.chip.models },
  ])
    assert.equal(
      readLiveZones({ ...liveFixture(), chip: odd }).chip,
      undefined,
    );
  // The zones view hands it on.
  const view = readZonesView({ at: 1, classZones: sent }).classZones;
  assert.deepEqual(Object.keys(view.chip.models), [GPT]);
});

test('derived rows follow the static table exactly (good stays above at every higher bin)', () => {
  // Every static row is reproduced from its own bins and its class's typical.
  for (const c of Object.values(PAY_ZONE_TABLE))
    for (const r of Object.values(c.models)) {
      const d = zoneRow(r.usd, c.typical);
      assert.deepEqual(
        [d.fair, d.good, d.great, d.top, !!d.steady],
        [r.fair, r.good, r.great, r.top, !!r.steady],
      );
    }
  // A dip after the first bin above typical moves "good" up to where it holds.
  const usd = [0.01, 0.07, 0.03, 0.08, 0.09, null, null, null];
  assert.equal(zoneThreshold(usd, 0.05, 1), 0.5);
  assert.equal(zoneRow(usd, 0.05).top, 1);
  assert.equal(
    zoneRow([null, null, null, null, null, null, null, 0.2], 0.05).top,
    null,
  );
  assert.equal(zoneRow(Array(8).fill(null), 0.05), null);
});

test('no network view (or an empty one): the static table, unchanged', () => {
  assert.equal(zoneTable(null), PAY_ZONE_TABLE);
  assert.deepEqual(zoneTable({ generatedAt: 1, classes: {} }), PAY_ZONE_TABLE);
  const z = zonesFor(QWEN38, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
    table: OCT8,
  });
  assert.equal(z.from, 'table');
  assert.equal(
    sourceText(z, (c) => c),
    `Macs like this one (M5 Pro|48), ${PAY_ZONE_TABLE_RANGE}`,
  );
});

test('per class x model the row with more usable bins wins whole, never a mix', () => {
  const table = zoneTable(readLiveZones(liveFixture()), OCT8);
  const cls = table['M5 Pro|48'];
  // The yardstick for network rows: the static table's gemma typical (ten-minute basis).
  assert.equal(cls.typicalFrom, 'table');
  assert.equal(cls.typical, OCT8['M5 Pro|48'].typical);
  // gpt-oss: the network's 7 bins beat the table's 6.
  assert.equal(cls.models['gpt-oss'].from, 'network');
  assert.deepEqual(cls.models['gpt-oss'].usd, [
    0.002,
    0.005,
    0.006,
    0.006,
    0.009,
    0.012,
    0.004,
    null,
  ]);
  assert.equal(cls.models['gpt-oss'].good, null);
  // qwen3.5-9b had no static row: now it has zones from the network.
  const q9 = zonesFor(QWEN359, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
    table,
  });
  assert.deepEqual(
    [q9.kind, q9.source, q9.from, q9.fair, q9.good, q9.great, q9.top],
    ['zones', 'class', 'network', 0.25, null, null, 0.75],
  );
  assert.equal(
    sourceText(q9, (c) => c),
    'Macs like this one (M5 Pro|48), up to 31 days',
  );
  // Without the network row: the stand-in's (M4 Pro 48 GB has one), labelled.
  const fixed = zonesFor(QWEN359, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
    table: OCT8,
  });
  assert.deepEqual([fixed.source, fixed.cell], ['similar', 'M4 Pro|48']);
  // qwen3.6: 2 usable network bins (11 windows don't count) vs the static row's 3: the static
  // row, whole and as it is.
  assert.deepEqual(cls.models['qwen3.6'], {
    ...OCT8['M5 Pro|48'].models['qwen3.6'],
    from: 'table',
  });
  // gemma had no network row: the static row stays.
  assert.equal(cls.models.gemma.from, 'table');
  // An unpriced model's all-null bins make no row.
  assert.equal(cls.models['unpriced-9b'], undefined);
  // A tie goes to the network: the same count of usable bins.
  const tie = zoneTable(
    readLiveZones(
      liveFixture({
        'M5 Pro|48': {
          typical: null,
          typicalWindows: 0,
          models: {
            [QWEN36]: bins(0.01, 0.02, 0.03, 0.04, null, null, null, null),
          },
        },
      }),
    ),
    OCT8,
  );
  assert.equal(tie['M5 Pro|48'].models['qwen3.6'].from, 'network');
  // The $/h at this load reads the row the zones came from.
  const gpt = zonesFor(GPT, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
    table,
  });
  assert.equal(classPayAt(GPT, gpt, 0.05, table), 0.002);
  assert.equal(classPayAt(GPT, gpt, 0.05, OCT8), null); // the static table's first bin is empty
});

test('Ternary Bonsai 2 9B is a family of its own: no data yet, never the 27B’s rows (Oct 15)', () => {
  const nine = 'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit';
  const bonsai = 'ternary-bonsai-2-27b';
  assert.deepEqual([shortKey(nine), shortKey(bonsai)], ['bonsai-9b', 'bonsai']);
  // The class table has a row for the 27B (M5 Pro 48 GB borrows M4 Pro 48 GB's), none for the 9B.
  assert.equal(zonesFor(bonsai, context).source, 'similar');
  const none = zonesFor(nine, context);
  assert.deepEqual([none.source, none.kind], ['none', 'none']);
  assert.equal(thresholdText(none), 'not enough data to say what pays');
  // Its network pay, once the site publishes any, is read under its own key; the 27B is as before.
  const live = liveFixture();
  const paid = [0.004, 0.02, 0.05, 0.07, null, null, null, null];
  live.classes['M5 Pro|48'].models[nine] = bins(...paid);
  const table = zoneTable(readLiveZones(live), OCT8);
  const own = zonesFor(nine, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|48',
    table,
  });
  assert.deepEqual(
    [own.kind, own.source, own.from],
    ['zones', 'class', 'network'],
  );
  assert.equal(zonesFor(bonsai, { ...context, table }).source, 'similar');
});

test('network rows use the static gemma typical until the site publishes its ten-minute median', () => {
  const fixed = OCT8['M5 Pro|48'].typical;
  // Today: no published median, so network rows compare with the static table's typical (the
  // ten-minute basis of the bins; never the median of hourly means, Strategy Lab Oct 1).
  const today = zoneTable(readLiveZones(liveFixture()), OCT8)['M5 Pro|48'];
  assert.deepEqual([today.typical, today.typicalFrom], [fixed, 'table']);
  assert.deepEqual(today.models['gpt-oss'], {
    ...zoneRow(today.models['gpt-oss'].usd, fixed),
    from: 'network',
    hours: today.models['gpt-oss'].hours,
    // The bins' ten-minute windows travel with a network row (the reasons a bin is empty).
    windows: [40, 40, 40, 40, 40, 40, 40, 0],
  });
  assert.ok(today.models['gpt-oss'].hours > 0);
  // The hook: the site's median ten-minute gemma $/h, once it stands on 48 hours of windows.
  const withMedian = (
    windows,
    cell = 'M5 Pro|48',
    typical = 0.06,
    extra = {},
  ) => {
    const f = liveFixture(extra);
    f.classes[cell].typical = typical;
    f.classes[cell].typicalWindows = windows;
    return zoneTable(readLiveZones(f), OCT8);
  };
  assert.equal(LIVE_TYPICAL_MIN_WINDOWS, 288);
  const short = withMedian(LIVE_TYPICAL_MIN_WINDOWS - 1)['M5 Pro|48'];
  assert.deepEqual([short.typical, short.typicalFrom], [fixed, 'table']);
  const published = withMedian(LIVE_TYPICAL_MIN_WINDOWS)['M5 Pro|48'];
  assert.deepEqual(
    [published.typical, published.typicalFrom],
    [0.06, 'network'],
  );
  assert.deepEqual(published.models['gpt-oss'], {
    ...zoneRow(published.models['gpt-oss'].usd, 0.06),
    from: 'network',
    hours: today.models['gpt-oss'].hours,
    windows: today.models['gpt-oss'].windows,
  });
  // Static rows stay exactly as they are whatever the yardstick.
  assert.deepEqual(published.models['qwen3.6'], {
    ...OCT8['M5 Pro|48'].models['qwen3.6'],
    from: 'table',
  });
  // A Mac without its own gemma history compares with its class's yardstick.
  const reference = (table) =>
    referenceTypical({
      reference: null,
      cell: 'M5 Pro|48',
      managerBar: null,
      table,
    }).usdPerHour;
  assert.equal(reference(zoneTable(readLiveZones(liveFixture()), OCT8)), fixed);
  assert.equal(reference(withMedian(LIVE_TYPICAL_MIN_WINDOWS)), 0.06);
  // A class the static table lacks has no yardstick until the median is published: it is left
  // out and the card keeps the static table's nearest memory size (as before).
  const small = {
    'M5 Pro|24': {
      typical: null,
      typicalWindows: 0,
      models: { [GEMMA]: bins(0.01, 0.02, 0.04, 0.05, null, null, null, null) },
    },
  };
  const without = zoneTable(readLiveZones(liveFixture(small)), OCT8);
  assert.equal(without['M5 Pro|24'], undefined);
  const near = zonesFor(GEMMA, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|24',
    table: without,
  });
  // No yardstick, no row: a 24 GB Mac gets no stand-in (BK Strategy Lab), so generic zones.
  assert.deepEqual(
    [near.source, near.cell, near.from],
    ['generic', null, undefined],
  );
  const own = zonesFor(GEMMA, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|24',
    table: withMedian(LIVE_TYPICAL_MIN_WINDOWS, 'M5 Pro|24', 0.03, small),
  });
  assert.deepEqual(
    [own.source, own.cell, own.from, own.good],
    ['class', 'M5 Pro|24', 'network', 0.25],
  );
});

test('the live file of Oct 2 (zones collected for under an hour) changes no row yet', () => {
  // BK Release's file as fetched (native/network_view_zones_fixture.json): every bin has fewer
  // than 12 windows and there is no gemma_typical yet, so the card keeps the static table.
  const live = JSON.parse(
    fs.readFileSync(
      new URL('../native/network_view_zones_fixture.json', import.meta.url),
      'utf8',
    ),
  );
  const classes = {};
  for (const [ci, byModel] of Object.entries(live.zones)) {
    const cell = live.classes[Number(ci)];
    if (cell.endsWith('|all')) continue; // as network_view.class_zones
    classes[cell] = {
      typical: null,
      typicalWindows: 0,
      models: Object.fromEntries(
        Object.entries(byModel).map(([mi, row]) => [
          live.models[Number(mi)],
          row,
        ]),
      ),
    };
  }
  const read = readLiveZones({ generatedAt: 1, classes });
  assert.equal(Object.keys(read.classes).length, 29);
  assert.deepEqual(read.classes['M5 Pro|48'].models[GEMMA].slice(0, 2), [
    [0, null],
    [0, null],
  ]);
  const table = zoneTable(read);
  assert.deepEqual(
    Object.keys(table).sort(),
    Object.keys(PAY_ZONE_TABLE).sort(),
  );
  for (const [cell, c] of Object.entries(PAY_ZONE_TABLE)) {
    assert.deepEqual(
      Object.keys(table[cell].models).sort(),
      Object.keys(c.models).sort(),
    );
    for (const [key, row] of Object.entries(c.models))
      assert.deepEqual(
        { ...table[cell].models[key], from: 'table' },
        { ...row, from: 'table' },
      );
  }
});

test('the fine print names where class zones come from', () => {
  const live = {
    kind: 'zones',
    source: 'class',
    cell: 'M5 Pro|48',
    from: 'network',
  };
  const fixed = {
    kind: 'zones',
    source: 'similar',
    cell: 'M5 Pro|48',
    from: 'table',
  };
  const own = { kind: 'zones', source: 'own', cell: null };
  assert.equal(
    classPeriodNote([live, own]),
    'from up to 31 days of Macs like yours',
  );
  assert.equal(classPeriodNote([fixed]), `from ${PAY_ZONE_TABLE_RANGE}`);
  assert.equal(
    classPeriodNote([live, fixed]),
    `from up to 31 days of Macs like yours and from ${PAY_ZONE_TABLE_RANGE}`,
  );
  assert.equal(classPeriodNote([own]), '');
});

// -- Loaded Macs only (Andrew, Oct 3): how each network row's Macs were counted ---------------

test('network rows carry the site’s method; the static table counts only Macs with the model loaded', () => {
  const live = liveFixture();
  const c48 = live.classes['M5 Pro|48'];
  c48.methods = {
    [GPT]: 'legacy',
    [QWEN359]: 'loaded',
    [QWEN36]: 'legacy', // its static row stays whole: no method on it
    'unknown-model': 'loaded', // no bins sent: dropped
  };
  c48.typicalMethod = 'legacy';
  const read = readLiveZones(live);
  assert.deepEqual(read.classes['M5 Pro|48'].methods, {
    [GPT]: 'legacy',
    [QWEN359]: 'loaded',
    [QWEN36]: 'legacy',
  });
  assert.equal(read.classes['M5 Pro|48'].typicalMethod, 'legacy');
  const table = zoneTable(read, OCT8);
  const rows = table['M5 Pro|48'].models;
  // gpt-oss: a 'legacy' row, so the static (loaded-only) row, never the network's (Andrew, Oct 6:
  // earnings figures count only Macs with the model loaded).
  assert.deepEqual(rows['gpt-oss'], {
    ...OCT8['M5 Pro|48'].models['gpt-oss'],
    from: 'table',
  });
  assert.equal(rows['qwen3.5-9b'].method, 'loaded');
  assert.equal(rows['qwen3.6'].from, 'table');
  assert.equal('method' in rows['qwen3.6'], false);
  // The network yardstick isn't used yet (0 windows), so its method isn't either.
  assert.equal(table['M5 Pro|48'].typicalMethod, undefined);
  const gpt = tableZones(GPT, 'M5 Pro|48', table);
  assert.notEqual(gpt.from, 'network');
  assert.notEqual(zonesMethod(gpt), 'legacy');
  assert.equal(zonesMethod(tableZones(QWEN36, 'M5 Pro|48', table)), 'loaded');
  // Bad values are dropped; without the fields nothing new is said.
  c48.methods = { [GPT]: 'later', [QWEN359]: 3 };
  c48.typicalMethod = 'x';
  const odd = readLiveZones(live).classes['M5 Pro|48'];
  assert.equal('methods' in odd, false);
  assert.equal('typicalMethod' in odd, false);
  const plain = tableZones(
    GPT,
    'M5 Pro|48',
    zoneTable(readLiveZones(liveFixture()), OCT8),
  );
  assert.equal(plain.from, 'network');
  assert.equal('method' in plain, false);
  assert.equal(zonesMethod(plain), null);
});

test('a network row still counted the older way is never used; it takes over once the site counts it loaded', () => {
  // Qwen3.8 on M5 Pro 48 GB: the static (loaded-only) row has 6 usable bins; the network's 8.
  const fixed = OCT8['M5 Pro|48'].models['qwen3.8'];
  const liveTable = (method) => {
    const l = liveFixture();
    const c48 = l.classes['M5 Pro|48'];
    c48.models[QWEN38] = bins(0.01, 0.02, 0.05, 0.08, 0.12, 0.16, 0.2, 0.25);
    c48.methods = {
      ...(method ? { [QWEN38]: method } : {}),
      [GPT]: method ?? 'legacy',
    };
    return zoneTable(readLiveZones(l), OCT8);
  };
  // 'legacy': the table's row, whole; gpt-oss gets the table's row too, never the network's older
  // count (Andrew, Oct 6: a 'legacy' Qwen 3.5 9B row read ~$0.19/hr, 10x Gemma).
  const older = liveTable('legacy');
  const rows = older['M5 Pro|48'].models;
  assert.equal(rows['qwen3.8'].from, 'table');
  assert.deepEqual(rows['qwen3.8'].usd, fixed.usd);
  assert.equal('method' in rows['qwen3.8'], false);
  assert.equal(zonesMethod(tableZones(QWEN38, 'M5 Pro|48', older)), 'loaded');
  assert.deepEqual(rows['gpt-oss'], {
    ...OCT8['M5 Pro|48'].models['gpt-oss'],
    from: 'table',
  });
  // The site switches the row to 'loaded' (>= 50 loaded windows): the network row takes over.
  const loaded = liveTable('loaded')['M5 Pro|48'].models;
  assert.equal(loaded['qwen3.8'].from, 'network');
  assert.equal(loaded['qwen3.8'].method, 'loaded');
  assert.equal(loaded['qwen3.8'].usd.filter((v) => v != null).length, 8);
  // An older backend that doesn't say: the bin rule as before.
  assert.equal(liveTable(null)['M5 Pro|48'].models['qwen3.8'].from, 'network');
});

test('the card’s fine print says how the class rows’ Macs were counted', () => {
  const z = (from, method) => ({
    kind: 'zones',
    source: 'class',
    cell: 'M5 Pro|48',
    from,
    ...(method ? { method } : {}),
  });
  assert.equal(
    classMethodNote([z('table'), z('network', 'loaded')]),
    'Only Macs that had the model loaded count.',
  );
  assert.equal(
    classMethodNote([z('table'), z('network', 'legacy')]),
    'Some figures are older ones that also count Macs that offered the model without it loaded.',
  );
  assert.equal(
    classMethodNote([z('table')], 'legacy'),
    'Some figures are older ones that also count Macs that offered the model without it loaded.',
  );
  // A network row that doesn't say (an older backend): no note; no class rows: none.
  assert.equal(classMethodNote([z('table'), z('network')]), '');
  assert.equal(classMethodNote([{ kind: 'zones', source: 'own' }]), '');
});

// -- Starting zones (b52, Andrew Oct 3: use the starting estimates wherever a Mac has little
// history of its own) --------------------------------------------------------------------------

const startCurve = (over = {}) => ({
  level: 0.2,
  exponent: 0.5,
  range: [0.6, 1.3],
  sameHardware: true,
  thin: false,
  paysRarely: false,
  macs: 40,
  span: [0.05, 1.5],
  ...over,
});

test('starting zones: from the starting curve where this Mac has too little history', () => {
  const starting = (m) => (m === 'mystery-model' ? startCurve() : null);
  // Nothing else known: the starting curve's zones, not "not enough data".
  const z = zonesFor('mystery-model', { ...context, starting });
  assert.equal(z.source, 'starting');
  assert.equal(z.kind, 'zones');
  // 0.2 * (p + 0.01) ** 0.5 = 0.5 x, 1 x, 2 x typical (0.097); stops at the measured top, 1.5.
  const at = (k) => ((k * TYPICAL) / 0.2) ** 2 - 0.01;
  assert.ok(Math.abs(z.fair - at(0.5)) < 1e-12);
  assert.ok(Math.abs(z.good - at(1)) < 1e-12);
  assert.ok(Math.abs(z.great - at(2)) < 1e-12);
  assert.equal(z.top, 1.5);
  assert.equal(
    sourceText(z, (c) => c),
    'BloomGauge’s starting estimates for Macs like yours',
  );
  assert.match(startingNote([z]), /^Zones marked as a starting estimate/);
  assert.match(startingNote([z]), /more so from few Macs\.$/);
  assert.equal(startingNote([zonesFor(GEMMA, context)]), '');
  // Without starting curves (an older backend) the order is as before.
  assert.equal(zonesFor('mystery-model', context).kind, 'none');
  assert.equal(startingZones(startCurve(), null), null);
});

test('starting zones never replace this Mac’s own curve or its class’s row', () => {
  const starting = () => startCurve({ level: 5 });
  // Enough own history (8+ steady half-hours): own zones, unchanged.
  assert.deepEqual(
    zonesFor(GEMMA, { ...context, starting }),
    zonesFor(GEMMA, context),
  );
  // Too little here, but the class has a row: the class row.
  assert.deepEqual(
    zonesFor(QWEN36, { ...context, starting }),
    zonesFor(QWEN36, context),
  );
  // A stand-in class's row loses to this class's own starting curve, but not to a thin one or
  // one from other Macs.
  const bonsai = 'ternary-bonsai-2-27b';
  assert.equal(zonesFor(bonsai, { ...context, starting }).source, 'starting');
  for (const over of [{ thin: true }, { sameHardware: false }])
    assert.equal(
      zonesFor(bonsai, { ...context, starting: () => startCurve(over) }).source,
      'similar',
    );
  // Where there'd be generic zones or none, this class's curve even from few Macs, labelled.
  const nemotron = 'nvidia-nemotron-3.5-lightning';
  const few = zonesFor(nemotron, {
    ...context,
    starting: () => startCurve({ thin: true }),
  });
  assert.equal(few.source, 'starting');
  assert.equal(
    sourceText(few, (c) => c),
    'BloomGauge’s starting estimates for Macs like yours (few Macs so far)',
  );
  // Never another class's curve (it would overstate this Mac) or one that rarely pays.
  for (const over of [{ sameHardware: false }, { paysRarely: true }])
    assert.deepEqual(
      zonesFor(nemotron, { ...context, starting: () => startCurve(over) }),
      zonesFor(nemotron, context),
    );
});

test('a starting row’s $/h is the starting curve at the demand this Mac would see', () => {
  const c = startCurve();
  const z = startingZones(c, TYPICAL);
  const reading = { serving: false, pressure: 1.2, load: 12, warm: 11 };
  const e = rowEstimate(
    'mystery-model',
    z,
    undefined,
    curves,
    reading,
    undefined,
    c,
  );
  // Not serving: load / (warm + 1) = 1.
  assert.ok(Math.abs(e.usd - 0.2 * 1.01 ** 0.5) < 1e-12);
  assert.equal(e.basis, 'starting');
  const usd = (n) => `$${n.toFixed(3)}`;
  assert.equal(
    estimateText(e, usd, (x) => x),
    'Starting estimate from Macs like yours: about $0.201/h at this load',
  );
  const thin = startCurve({ thin: true });
  assert.equal(
    estimateText(
      rowEstimate(
        'm',
        startingZones(thin, TYPICAL),
        undefined,
        null,
        reading,
        undefined,
        thin,
      ),
      usd,
      (x) => x,
    ),
    'Starting estimate from Macs like yours (few Macs so far): about $0.201/h at this load',
  );
  // Never an all-hardware curve, nor one that rarely pays.
  assert.equal(
    startingZones(startCurve({ sameHardware: false }), TYPICAL),
    null,
  );
  assert.equal(startingZones(startCurve({ paysRarely: true }), TYPICAL), null);
  // No reading or no curve: no $.
  assert.equal(
    rowEstimate('m', z, undefined, curves, null, undefined, c),
    null,
  );
  assert.equal(rowEstimate('m', z, undefined, curves, reading), null);
});

test('network-scale starting zones: a wide guide for any class, labelled, never first', () => {
  const scale = startCurve({
    sameHardware: false,
    scale: 'network',
    thin: true,
    range: [0.5, 2],
  });
  const z = startingZones(scale, TYPICAL);
  assert.equal(z.source, 'starting');
  assert.equal(z.scale, true);
  assert.equal(z.exact, false);
  // Used where nothing else is known (a model with no class row), but not over a stand-in row.
  const nemotron = 'nvidia-nemotron-3.5-lightning';
  const got = zonesFor(nemotron, { ...context, starting: () => scale });
  assert.equal(got.source, 'starting');
  assert.equal(got.scale, true);
  assert.equal(
    sourceText(got, (c) => c),
    'a rough estimate from all Macs on the network (Darkbloom’s served tokens, any class)',
  );
  assert.match(startingNote([got]), /^Rough estimates come from the tokens/);
  assert.doesNotMatch(startingNote([got]), /built-in figures/);
  // Both kinds on one card: both sentences.
  const own = startingZones(startCurve(), TYPICAL);
  assert.match(startingNote([got, own]), /built-in figures.*Rough estimates/);
  // Still never an all-hardware curve that is not the network scale, nor one that rarely pays.
  assert.equal(
    startingZones(startCurve({ sameHardware: false }), TYPICAL),
    null,
  );
  assert.equal(startingZones({ ...scale, paysRarely: true }, TYPICAL), null);
  // The $/h is flagged scale, in plain words.
  const reading = { serving: false, pressure: 1.2, load: 12, warm: 11 };
  const e = rowEstimate('m', z, undefined, null, reading, undefined, scale);
  assert.equal(e.basis, 'starting');
  assert.equal(e.scale, true);
  const usd = (n) => `$${n.toFixed(3)}`;
  assert.match(
    estimateText(e, usd, (x) => x),
    /^Rough estimate from all Macs on the network: about \$/,
  );
  // Never leads the card over a firm figure, even when higher.
  const ranked2 = (model, usd, over = {}) => ({
    model,
    zone: 'good',
    estimate: { usd, ...over },
    requests: 1,
  });
  const { rows } = topRows(
    [
      ranked2('rough', 0.5, { basis: 'starting', scale: true }),
      ranked2('firm', 0.05, { basis: 'own' }),
      ranked2('firm2', 0.04, { basis: 'own' }),
    ],
    { serving: null, hold: null, now: 0 },
  );
  assert.equal(rows[0].model, 'firm');
  assert.ok(rows.some((r) => r.model === 'rough'));
});

test('the zones view passes starting curves through raw', () => {
  const v = readZonesView({
    manager: null,
    startingCurves: { a: { level: 1 } },
  });
  assert.deepEqual(v.startingCurves, { a: { level: 1 } });
  assert.equal(readZonesView({ manager: null }).startingCurves, undefined);
});

test('the zones view passes what the typical Mac earned through raw, beside the starting curves', () => {
  const typicalNow = { at: 1, edges: [0], models: {} };
  const v = readZonesView({ manager: null, typicalNow });
  assert.deepEqual(v.typicalNow, typicalNow);
  assert.equal(v.startingCurves, undefined);
  assert.equal(readZonesView({ manager: null }).typicalNow, undefined);
  // An older backend's pooled curves are not read any more (Oct 26: "shared" became "typical Mac now").
  const old = readZonesView({
    manager: null,
    pooledCurves: { a: { level: 1 } },
  });
  assert.equal(old.pooledCurves, undefined);
  assert.equal(old.typicalNow, undefined);
});

// -- The card's yardstick since beta 56: this Mac's own hours, all models (Andrew, Oct 7) -------

// Andrew's Mac, Oct 7 12:19 (scratchpad q9b: zones.json, day.json, week.json; collector.mac_reference
// read-only from its history at the same time: 168 warm hours, 7 models).
const OCT7 = {
  mac: { hours: 168, p50: 0.065268, p75: 0.111975, p90: 0.146507 },
  gemma: { hours: 62, usdPerHour: 0.063704, p25: 0.035222, p75: 0.116879 },
  curves: {
    saturation: 2,
    floor: 0.01,
    models: {
      [GEMMA]: {
        level: 0.176148,
        exponent: 0.7,
        factor: 1,
        hours: 435.18,
        periods: 955,
        minPressure: 0.0596,
        maxPressure: 2.2515,
      },
      [QWEN359]: {
        level: 0.090394,
        exponent: 0.179,
        factor: 0.9841,
        hours: 20.95,
        periods: 53,
        minPressure: 0.051,
        maxPressure: 2.9299,
      },
      [QWEN38]: {
        level: 0.054101,
        exponent: 0.8446,
        factor: 0.5578,
        hours: 24.32,
        periods: 56,
        minPressure: 0.0995,
        maxPressure: 2.0068,
      },
      'nvidia-nemotron-3.5-lightning': {
        level: 0.044984,
        exponent: 0.9989,
        factor: 0.636,
        hours: 7.37,
        periods: 19,
        minPressure: 0.0104,
        maxPressure: 3.6724,
      },
      [QWEN35]: {
        level: 0.112074,
        exponent: 0.6358,
        factor: 0.5617,
        hours: 19.52,
        periods: 41,
        minPressure: 0.0411,
        maxPressure: 3.5635,
      },
    },
  },
  // Load now (loadReading): pressure, requests, warm Macs.
  now: {
    [GEMMA]: [0.479385, 170.29, 355.14],
    [QWEN359]: [0.281771, 31, 110],
    [QWEN38]: [0.112, 10.29, 91.57],
    'nvidia-nemotron-3.5-lightning': [0.230941, 16.43, 71.14],
    [QWEN35]: [0.02275, 2.29, 100.86],
    [QWEN36]: [0.064485, 16.71, 259.14],
  },
};
const cents = (v) => `${(v * 100).toFixed(2)}¢`;
const gemmaUsual = (reference = OCT7.gemma) =>
  referenceTypical({ reference, cell: 'M5 Pro|48', managerBar: null });

test('the yardstick is this Mac’s own hours: Fair from p50, Good from p75, Great from p90', () => {
  const y = cardYardstick(OCT7.mac, gemmaUsual());
  assert.equal(y.basis, 'mac');
  assert.equal(y.typical, 0.111975);
  assert.deepEqual(y.levels, {
    fair: 0.065268,
    good: 0.111975,
    great: 0.146507,
  });
  assert.ok(Math.abs(y.steps.fair - 0.065268 / 0.111975) < 1e-12);
  assert.equal(y.steps.good, 1);
  assert.ok(Math.abs(y.steps.great - 0.146507 / 0.111975) < 1e-12);
  // Class rows compare with the same $/h.
  assert.deepEqual(yardstickContext(y), {
    typical: 0.111975,
    steps: y.steps,
    classRows: 'typical',
  });
  assert.equal(
    yardstickText(y, cents),
    'Good = pays at least a good hour on this Mac (11.20¢/h: better than 3 in 4 hours, all models, last 7 days)',
  );
  // Beta 57: one scale for the card and the Pulse (lib/pulse-ruler.ts), said once in the note.
  assert.equal(
    yardstickNote(y, cents),
    'Fair, Good and Great compare a model’s pay at its Load with this Mac’s own hours over the last 7 days, whatever model it served: Fair = at least its usual hour (6.53¢/h, better than half of them), Good = a good hour (11.20¢/h, better than 3 in 4), Great = a top hour (14.65¢/h, better than 9 in 10). Hours count when a model was loaded and ready, paid credits only (no base rewards); hours that paid nothing count too. The Pulse places what this Mac earns now on the same scale.',
  );
});

test('under 24 warm hours (or no usual hour that pays): Gemma’s usual, as before beta 56', () => {
  const before = cardYardstick(null, gemmaUsual());
  assert.deepEqual(before, {
    basis: 'gemma',
    typical: 0.063704,
    steps: DEFAULT_STEPS,
    levels: null,
    p25: 0.035222,
    p75: 0.116879,
  });
  assert.deepEqual(yardstickContext(before), {
    typical: 0.063704,
    steps: DEFAULT_STEPS,
    classRows: 'class',
  });
  assert.equal(
    yardstickText(before, cents),
    'Good = pays at least what Gemma usually pays (6.37¢/h)',
  );
  assert.equal(yardstickNote(before, cents), '');
  assert.equal(MAC_REFERENCE_MIN_HOURS, 24);
  for (const mac of [
    undefined,
    { ...OCT7.mac, hours: 23 },
    { hours: 23, p50: null, p75: null, p90: null }, // what the backend sends below 24 hours
    { ...OCT7.mac, p50: 0 }, // its usual warm hour paid nothing: every model would read Fair
    { ...OCT7.mac, p90: null },
    { ...OCT7.mac, p75: 0.05 }, // out of order: not percentiles
  ])
    assert.deepEqual(
      cardYardstick(mac, gemmaUsual()),
      before,
      JSON.stringify(mac),
    );
  // No gemma history of its own either: the class's typical gemma, no middle half.
  const cls = cardYardstick(null, gemmaUsual(null));
  assert.deepEqual(
    [cls.basis, cls.typical, cls.p25, cls.p75],
    ['gemma', PAY_ZONE_TABLE['M5 Pro|48'].typical, null, null],
  );
  // Nothing at all: no yardstick, no zones from a curve.
  const none = cardYardstick(null, {
    usdPerHour: null,
    basis: null,
    p25: null,
    p75: null,
  });
  assert.equal(none.typical, null);
  assert.equal(
    zonesFor(GEMMA, {
      curves: OCT7.curves,
      ...yardstickContext(none),
      cell: null,
    }).source,
    'generic',
  );
});

test('one yardstick for Model demand and Control → Manager’s rule (viewYardstick), one set of levels', () => {
  // Nightly check Oct 8: Manager's rule coloured Fair / Good / Great at ½x / 1x / 2x home's usual
  // while Model demand used this Mac's own hours. Both now read viewYardstick from the zones view.
  const view = {
    reference: OCT7.gemma,
    macReference: OCT7.mac,
    cell: 'M5 Pro|48',
  };
  const { reference, yardstick } = viewYardstick(view, null, PAY_ZONE_TABLE);
  assert.deepEqual(reference, gemmaUsual());
  assert.deepEqual(yardstick, cardYardstick(OCT7.mac, gemmaUsual()));
  assert.deepEqual(yardstickLevels(yardstick), {
    fair: 0.065268,
    good: 0.111975,
    great: 0.146507,
  });
  // Under 24 warm hours: Gemma's usual on this Mac at ½x / 1x / 2x, the same fallback.
  const early = viewYardstick(
    { ...view, macReference: { hours: 23, p50: null, p75: null, p90: null } },
    null,
    PAY_ZONE_TABLE,
  ).yardstick;
  assert.equal(early.basis, 'gemma');
  assert.deepEqual(yardstickLevels(early), {
    fair: 0.063704 / 2,
    good: 0.063704,
    great: 0.063704 * 2,
  });
  // No Gemma history of its own: its class's typical Gemma.
  const cls = viewYardstick(
    { ...view, reference: null, macReference: null },
    null,
    PAY_ZONE_TABLE,
  ).yardstick;
  assert.equal(yardstickLevels(cls).good, PAY_ZONE_TABLE['M5 Pro|48'].typical);
  // An older backend (no reference at all): the Manager's home pay, as on the card before.
  const old = viewYardstick(
    { reference: undefined, macReference: null, cell: 'M5 Pro|48' },
    { evidence: { homeUsdPerHour: 0.08 }, home: { usdPerHour: 0.07 } },
    PAY_ZONE_TABLE,
  );
  assert.equal(old.reference.basis, 'manager');
  assert.equal(yardstickLevels(old.yardstick).good, 0.08);
  // Nothing to compare with: no levels, no zones.
  assert.equal(
    yardstickLevels(
      viewYardstick(
        { reference: null, macReference: null, cell: null },
        null,
        PAY_ZONE_TABLE,
      ).yardstick,
    ),
    null,
  );
  // The screens: both read it here, and Manager's rule shows Model demand's key line.
  const read = (f) =>
    fs.readFileSync(new URL('../' + f, import.meta.url), 'utf8');
  const card = read('components/dashboard/demand-glance.tsx');
  const rules = read('components/dashboard/switch-rules.tsx');
  assert.match(card, /viewYardstick\(view, manager, table\)/);
  assert.doesNotMatch(card, /cardYardstick\(|referenceTypical\(/);
  assert.match(
    rules,
    /viewYardstick\(\s*zonesView,\s*readManager\(zonesView\?\.manager\),\s*zoneTable\(zonesView\?\.classZones \?\? null\),\s*\)/,
  );
  assert.match(rules, /\/api\/optimizer\?view=zones&from=/);
  assert.match(rules, /yardstickText\(yardstick, paceCents\)/);
  assert.match(
    rules,
    /<ZoneKey markers manager=\{spike\} home=\{homeName\} vs=\{zoneVs\} \/>/,
  );
  assert.match(rules, /curveZones\(curves\[home\] \?\? null, levels\)/);
  const row = read('components/dashboard/switch-rules-row.tsx');
  assert.match(row, /zoneNow\(curve, levels, model\.pressureNow\)/);
  assert.match(row, /curveZones\(curve, levels\)/);
  // No "(0.5× home)" beside the swatches: Fair / Good / Great are never × home.
  assert.doesNotMatch(read('components/dashboard/pay-zone-bar.tsx'), /vsHome/);
});

test('every row compares with the same levels, the home model’s own row too', () => {
  const y = cardYardstick(OCT7.mac, gemmaUsual());
  const c = OCT7.curves;
  for (const model of [GEMMA, QWEN359, QWEN35]) {
    const z = zonesFor(model, {
      curves: c,
      ...yardstickContext(y),
      cell: 'M5 Pro|48',
    });
    assert.equal(z.source, 'own');
    // Each threshold is where this Mac's curve pays that level.
    for (const k of ['fair', 'good', 'great'])
      if (z[k] != null)
        assert.ok(
          Math.abs(curvePay(c.models[model], c, z[k]) - y.levels[k]) < 1e-9,
          `${model} ${k}`,
        );
  }
  // Gemma (home) is held to the same good hour as the rest, not to itself.
  const gemma = zonesFor(GEMMA, {
    curves: c,
    ...yardstickContext(y),
    cell: 'M5 Pro|48',
  });
  assert.equal(thresholdText(gemma), 'good from 0.51');
  // Starting zones read the same levels.
  const start = {
    level: 0.2,
    exponent: 0.6,
    sameHardware: true,
    thin: false,
    paysRarely: false,
    span: [0, 1.5],
  };
  const s = startingZones(start, y.typical, y.steps);
  assert.ok(Math.abs(0.2 * (s.fair + 0.01) ** 0.6 - y.levels.fair) < 1e-9);
  assert.ok(Math.abs(0.2 * (s.great + 0.01) ** 0.6 - y.levels.great) < 1e-9);
});

test('class rows are rebuilt against the same $/h (a stand-in’s scaled as its $/h is)', async () => {
  const { ratio } = await import('./similar-class.ts');
  const y = cardYardstick(OCT7.mac, gemmaUsual());
  const against = { typical: y.typical, steps: y.steps };
  // Qwen 3.6, M5 Pro 48 GB (the Sep 30-Oct 8 row: 0.0216 / 0.0493 / 0.0973 $/h in its first bins).
  const before = tableZones(QWEN36, 'M5 Pro|48', OCT8);
  assert.deepEqual([before.fair, before.good, before.great], [0.1, 0.25, null]);
  const after = tableZones(QWEN36, 'M5 Pro|48', OCT8, against);
  assert.deepEqual(
    [after.source, after.from, after.fair, after.good, after.great, after.top],
    ['class', 'table', 0.25, null, null, 0.5],
  );
  assert.deepEqual(
    zonesFor(QWEN36, {
      curves: null,
      ...yardstickContext(y),
      cell: 'M5 Pro|48',
      table: OCT8,
    }),
    after,
  );
  // On Gemma's usual the class row stays as built (its class's typical gemma).
  assert.deepEqual(
    zonesFor(QWEN36, {
      curves: null,
      ...yardstickContext(cardYardstick(null, gemmaUsual())),
      cell: 'M5 Pro|48',
      table: OCT8,
    }),
    before,
  );
  // A network row: rebuilt from its bins the same way.
  const table = zoneTable(readLiveZones(liveFixture()), OCT8);
  const gpt = tableZones(GPT, 'M5 Pro|48', table, against);
  const row = zoneRow(
    table['M5 Pro|48'].models['gpt-oss'].usd,
    y.typical,
    y.steps,
  );
  assert.deepEqual(
    [gpt.from, gpt.fair, gpt.good, gpt.great],
    ['network', row.fair, row.good, row.great],
  );
  // A stand-in's row (Qwen 3.5 9B from M4 Pro 48 GB): its bins count as its $/h shows, scaled
  // to this Mac's memory speed.
  const similar = tableZones(QWEN359, 'M5 Pro|48', OCT8, against);
  assert.equal(similar.source, 'similar');
  const k = ratio('M5 Pro|48', similar.cell);
  assert.notEqual(k, 1);
  const scaled = zoneRow(
    OCT8[similar.cell].models['qwen3.5-9b'].usd.map((v) =>
      v == null ? null : v * k,
    ),
    y.typical,
    y.steps,
  );
  assert.deepEqual(
    [similar.fair, similar.good, similar.great],
    [scaled.fair, scaled.good, scaled.great],
  );
});

test('Oct 7, Andrew’s Mac: Qwen 3.5 9B at ~$0.072/h reads Fair, not Good', () => {
  const c = OCT7.curves;
  const read = (model, y) => {
    const zones = zonesFor(model, {
      curves: c,
      ...yardstickContext(y),
      cell: 'M5 Pro|48',
      table: OCT8,
    });
    const [pressure, load, warm] = OCT7.now[model];
    const e = rowEstimate(
      model,
      zones,
      c.models[model],
      c,
      { serving: model === GEMMA, pressure, load, warm },
      OCT8,
    );
    return {
      zones,
      zone: zoneAt(pressure, zones),
      usd: e?.usd ?? null,
      text: thresholdText(zones),
    };
  };
  const before = cardYardstick(null, gemmaUsual());
  const after = cardYardstick(OCT7.mac, gemmaUsual());
  // Before: Good against Gemma's 72-h median ($0.0637), the screenshot's "good from 0.13".
  const was = read(QWEN359, before);
  assert.deepEqual([was.zone, was.text], ['good', 'good from 0.13']);
  assert.ok(Math.abs(was.usd - 0.0724) < 0.0005);
  // After: at least this Mac's usual hour ($0.0653), under a good one ($0.112).
  const now = read(QWEN359, after);
  assert.deepEqual(
    [now.zone, now.text],
    ['fair', 'fair from 0.15, never good so far'],
  );
  assert.equal(chipFor(now), 'Fair');
  // The others stay Quiet.
  for (const model of [QWEN38, 'nvidia-nemotron-3.5-lightning', QWEN35])
    assert.equal(read(model, after).zone, 'quiet', model);
  assert.equal(read(QWEN38, after).text, 'fair from 1.2, never good so far');
  assert.equal(read(QWEN35, after).text, 'good from 0.99');
  // Gemma, home, at Load 0.48: $0.107, just under a good hour (its row holds Good from 0.51
  // down to 0.9x of it, stableZone).
  const gemma = read(GEMMA, after);
  assert.ok(Math.abs(gemma.usd - 0.1068) < 0.0005);
  assert.equal(gemma.zone, 'fair');
  assert.equal(
    stableZone(
      [
        { at: 0, pressure: 0.55 },
        { at: 240, pressure: OCT7.now[GEMMA][0] },
      ],
      gemma.zones,
      240,
    ).zone,
    'good',
  );
  // Qwen 3.6 (Macs like yours, Sep 30–Oct 8: $0.022/h at Load 0.06, $0.097 at 0.25-0.5, under
  // a good hour): Quiet, Fair from 0.25.
  const q36 = zonesFor(QWEN36, {
    curves: c,
    ...yardstickContext(after),
    cell: 'M5 Pro|48',
    table: OCT8,
  });
  assert.equal(zoneAt(OCT7.now[QWEN36][0], q36), 'quiet');
  assert.equal(thresholdText(q36), 'fair from 0.25, never good so far');
});
const chipFor = (r) => zoneChipText(r.zone, r.zones);

test('the zones view reads this Mac’s own hours defensively', () => {
  const v = readZonesView({
    manager: null,
    macReference: {
      hours: 168,
      p50: 0.065268,
      p75: 0.111975,
      p90: 0.146507,
      models: 7,
    },
  });
  assert.deepEqual(v.macReference, OCT7.mac);
  assert.equal(readZonesView({ manager: null }).macReference, null);
  assert.equal(
    readZonesView({ manager: null, macReference: null }).macReference,
    null,
  );
  assert.equal(
    readZonesView({ manager: null, macReference: { p75: 1 } }).macReference,
    null,
  );
  assert.deepEqual(
    readZonesView({
      manager: null,
      macReference: { hours: 3, p50: -1, p75: 'x', p90: null },
    }).macReference,
    { hours: 3, p50: null, p75: null, p90: null },
  );
});

// -- The owner's Fair / Good / Great (Andrew, Oct 27: set by the owner, none until then) --------

test('the owner’s levels win; with none set there are no words; an older collector keeps its scale', () => {
  const mine = { fair: 0.05, good: 0.1, great: 0.15 };
  const y = cardYardstick(OCT7.mac, gemmaUsual(), { mine });
  assert.equal(y.basis, 'mine');
  assert.deepEqual(y.levels, mine);
  assert.equal(y.typical, 0.1);
  assert.equal(yardstickContext(y).classRows, 'typical');
  assert.equal(yardstickText(y, cents), 'Good = pays at least your Good level (10.00¢/h)');
  assert.match(yardstickNote(y, cents), /^Fair, Good and Great are your own levels: Fair from 5\.00¢\/h/);
  const unset = cardYardstick(OCT7.mac, gemmaUsual(), { mine: null });
  assert.equal(unset.basis, 'unset');
  assert.equal(unset.levels, null);
  assert.equal(unset.typical, null);
  assert.equal(yardstickLevels(unset), null);
  assert.equal(yardstickNote(unset, cents), '');
  assert.equal(yardstickText(unset, cents), 'Set your Fair, Good and Great to rate the zones');
  assert.equal(cardYardstick(OCT7.mac, gemmaUsual(), null).basis, 'mac');
});

test('pay levels are read defensively: unordered, zero or missing levels are none', () => {
  assert.equal(readPayLevels(null), null);
  assert.equal(readPayLevels('x'), null);
  assert.deepEqual(readPayLevels({}), { mine: null });
  for (const bad of [
    { fair: 0, good: 0.1, great: 0.2 },
    { fair: 0.1, good: 0.1, great: 0.2 },
    { fair: 0.1, good: 0.2, great: 0.15 },
    { fair: 0.1, good: '0.2', great: 0.3 },
  ])
    assert.equal(readPayLevels({ mine: bad }).mine, null);
  const view = readZonesView({ manager: null, payLevels: { mine: { fair: 0.05, good: 0.1, great: 0.15 } } });
  assert.deepEqual(view.payLevels, { mine: { fair: 0.05, good: 0.1, great: 0.15 } });
  assert.equal(readZonesView({ manager: null }).payLevels, null);
});

// -- The same-chip fallback (1.61 B2), on the real hosted file ----------------------------------

// native/network_view_m5pro_fixture.json: the hosted file of Oct 14 22:00 UTC as an M5 Pro 48 GB
// Mac gets it (network_view.class_zones). GPT-OSS has a row for M5 Pro 64 GB (two bins) and for
// the chip at any memory size, none for 48 GB; the static Oct 8 table (OCT8, the fixture these
// examples read) has a 48 GB row for it.
const REAL = JSON.parse(
  fs.readFileSync(
    new URL('../native/network_view_m5pro_fixture.json', import.meta.url),
    'utf8',
  ),
);
const realLive = () => readLiveZones(REAL.classZones);
const realChip = (cell = 'M5 Pro|48') => chipRows(realLive(), cell);
const realZones = (model, cell = 'M5 Pro|48', extra = {}) =>
  zonesFor(model, {
    curves: null,
    typical: null,
    cell,
    table: zoneTable(realLive(), OCT8),
    chip: realChip(cell),
    ...extra,
  });

test('same-chip rows: the file’s chip|all row, read like a class row, for this chip only', () => {
  const chip = realChip();
  assert.equal(chip.cell, 'M5 Pro|all');
  assert.deepEqual(Object.keys(chip.models).sort(), [
    'gemma',
    'gpt-oss',
    'qwen3.6',
    'qwen3.8',
  ]);
  // GPT-OSS: windows 0, 0, 7, 14, 7, 60, 333, 103; the bins under 12 windows are not used.
  assert.deepEqual(chip.models['gpt-oss'].usd, [
    null,
    null,
    null,
    0.0186,
    null,
    0.0127,
    0.0143,
    0.0162,
  ]);
  assert.deepEqual(
    chip.models['gpt-oss'].windows,
    [0, 0, 7, 14, 7, 60, 333, 103],
  );
  assert.ok(Math.abs(chip.models['gpt-oss'].hours - 87.3) < 0.05);
  // The same file for another chip, an unknown class, no chip block: nothing.
  assert.equal(chipRows(realLive(), 'M4 Max|128'), null);
  assert.equal(chipRows(realLive(), null), null);
  assert.equal(chipRows(null, 'M5 Pro|48'), null);
  assert.equal(chipRows({ ...realLive(), chip: undefined }, 'M5 Pro|48'), null);
  assert.equal(chipName('M5 Pro|all'), 'M5 Pro');
  assert.equal(chipName(null), '');
  // A row the site counts the old way is never used, nor a model with no usable bin.
  const old = realLive();
  old.chip.methods = { [GPT]: 'legacy' };
  old.chip.models[QWEN359] = [[11, 0.5], ...Array(7).fill([0, null])];
  const odd = chipRows(old, 'M5 Pro|48');
  assert.equal(odd.models['gpt-oss'], undefined);
  assert.equal(odd.models[QWEN359], undefined);
  assert.ok(odd.models.gemma);
});

test('the tile on the real file, M5 Pro 48 GB: GPT-OSS has no 48 GB row, so it gets the chip’s, in gray', () => {
  const gpt = realZones(GPT);
  assert.equal(gpt.source, 'chip');
  assert.equal(gpt.cell, 'M5 Pro|all');
  assert.equal(gpt.for, 'M5 Pro|48');
  assert.equal(gpt.from, 'network');
  assert.equal(gpt.kind, 'zones');
  assert.deepEqual(gpt.usd, [
    null,
    null,
    null,
    0.0186,
    null,
    0.0127,
    0.0143,
    0.0162,
  ]);
  assert.deepEqual(gpt.windows, [0, 0, 7, 14, 7, 60, 333, 103]);
  // About a fifth of Gemma's pay at any load: no Fair, Good or Great, whatever the demand.
  assert.deepEqual(
    [gpt.fair, gpt.good, gpt.great, gpt.top],
    [null, null, null, null],
  );
  assert.equal(thresholdText(gpt), 'low pay at any load seen');
  // Without the fallback it is the Oct 8 table's row (today's behaviour).
  const today = realZones(GPT, 'M5 Pro|48', { chip: null });
  assert.deepEqual([today.source, today.from], ['class', 'table']);
  // Models the class has a row for keep it: the file's zones for Gemma and Qwen 3.6, the
  // table's longer Qwen 3.8 row (6 usable bins to the chip's 4).
  for (const [model, from] of [
    [GEMMA, 'network'],
    [QWEN36, 'network'],
    [QWEN38, 'table'],
  ]) {
    const z = realZones(model);
    assert.deepEqual([z.source, z.cell, z.from], ['class', 'M5 Pro|48', from]);
    assert.deepEqual(z, realZones(model, 'M5 Pro|48', { chip: null }), model);
  }
  // No chip row for it: the stand-in stays.
  const nine = realZones(QWEN359);
  assert.deepEqual([nine.source, nine.cell], ['similar', 'M4 Pro|48']);
});

test('a class with no rows at all: the chip’s rows before generic zones, nothing for a model the chip lacks', () => {
  // M5 Pro 24 GB: not in the table or the file, no stand-in at 24 GB. Read against Gemma's usual.
  const z = (model) => realZones(model, 'M5 Pro|24', { typical: 0.0531 });
  const gemma = z(GEMMA);
  assert.deepEqual(
    [gemma.source, gemma.cell, gemma.for, gemma.good],
    ['chip', 'M5 Pro|all', 'M5 Pro|24', 0.25],
  );
  assert.equal(z(GPT).source, 'chip');
  assert.equal(z(QWEN38).source, 'chip');
  assert.equal(z(QWEN36).source, 'chip');
  // Before: generic zones (the same bins with a guess for the edges).
  assert.equal(
    realZones(GEMMA, 'M5 Pro|24', { typical: 0.0531, chip: null }).source,
    'generic',
  );
  // Nothing to read the bins against (no class entry, no yardstick): generic, as before.
  assert.equal(z(GEMMA) && realZones(GEMMA, 'M5 Pro|24').source, 'generic');
  // The chip has no row for it, and nothing else does: no zones at all.
  const nine = z(QWEN359);
  assert.deepEqual([nine.source, nine.kind], ['none', 'none']);
  // Another chip's Mac never reads this chip's rows.
  assert.notEqual(
    realZones(GEMMA, 'M4 Max|128', { typical: 0.1 }).source,
    'chip',
  );
  // The card's own yardstick (this Mac's hours) moves the chip's edges as it moves a class's.
  const own = realZones(GEMMA, 'M5 Pro|24', {
    ...yardstickContext(cardYardstick(OCT7.mac, gemmaUsual())),
  });
  assert.equal(own.source, 'chip');
  assert.notEqual(own.good, gemma.good);
});

test('same-chip rows against the class rows: network class rows always stand, a table row only when it has more bins', () => {
  const live = (over) => readLiveZones(liveFixture(over));
  const chipOf = (models) => ({
    ...liveFixture(),
    chip: { cell: 'M5 Pro|all', models },
  });
  const ask = (model, f, cell = 'M5 Pro|48') => {
    const l = readLiveZones(f);
    return zonesFor(model, {
      curves: null,
      typical: null,
      cell,
      table: zoneTable(l, OCT8),
      chip: chipRows(l, cell),
    });
  };
  // GPT-OSS: the network's class row (7 usable bins) always wins over any chip row.
  const full = bins(0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4);
  assert.equal(ask(GPT, chipOf({ [GPT]: full })).source, 'class');
  // Nemotron: no static row, none from the network: the chip's, ahead of the stand-in.
  const NEMO = 'nvidia-nemotron-3.5-lightning';
  const chipNemo = bins(0.003, 0.01, 0.04, null, null, null, null, null);
  const noRow = ask(NEMO, chipOf({ [NEMO]: chipNemo }));
  assert.deepEqual(
    [noRow.source, noRow.cell, noRow.top],
    ['chip', 'M5 Pro|all', 0.5],
  );
  // A class that has a row from the network for the model (Qwen 3.5 9B here) keeps it.
  assert.equal(ask(QWEN359, chipOf({ [QWEN359]: chipNemo })).source, 'class');
  // The static table's row (qwen3.6: 3 usable bins) stays against 2, goes to the chip's 3 or more.
  assert.equal(
    ask(
      QWEN36,
      chipOf({ [QWEN36]: bins(0.5, 0.5, null, null, null, null, null, null) }),
    ).source,
    'class',
  );
  // (the network's 2-bin row loses to the table's 3 first; then the chip decides)
  const chip3 = bins(0.003, 0.01, 0.04, null, null, null, null, null);
  const mixed = ask(QWEN36, chipOf({ [QWEN36]: chip3 }));
  assert.equal(mixed.source, 'chip');
  // A chip row the site counts the old way is not used.
  const legacy = chipOf({ [NEMO]: chipNemo });
  legacy.chip.methods = { [NEMO]: 'legacy' };
  assert.notEqual(ask(NEMO, legacy).source, 'chip');
  assert.equal(live({}).chip, undefined);
});

test('same-chip estimates: a rough $/h at this load, labelled, never above a firmer one', () => {
  const gpt = realZones(GPT);
  const at = (pressure) =>
    rowEstimate(GPT, gpt, undefined, null, {
      serving: false,
      pressure,
      load: 50,
      warm: 40,
    });
  // Bin 6 (1.5 to 2) of the chip row.
  const e = at(1.7);
  assert.deepEqual(e, { usd: 0.0143, basis: 'chip', cell: 'M5 Pro|all' });
  const money = (usd) => `$${usd.toFixed(3)}`;
  assert.equal(
    estimateText(e, money, (c) => c),
    `${CHIP_LABEL}: about $0.014/h at this load`,
  );
  assert.equal(CHIP_LABEL, 'Same chip, any memory');
  // No figure where the chip has too few windows (0.75 to 1: 7), or without a reading.
  assert.equal(at(0.9), null);
  assert.equal(at(null), null);
  assert.equal(
    sourceText(gpt, (c) => c),
    'M5 Pro Macs of any memory size, up to 31 days',
  );
  // The fine print appears only when a row uses the chip's.
  assert.match(chipNote([gpt]), /Same chip, any memory/);
  assert.match(
    chipNote([gpt]),
    /M5 Pro Macs of every memory size \(up to 31 days\),/,
  );
  assert.equal(chipNote([realZones(GEMMA)]), '');
});

test('a same-chip row is never named best or put first', () => {
  const est = (usd, basis = 'class') => ({ usd, basis });
  // By $/h as any row, a row with no estimate after every row with one.
  const chipRow = { model: GPT, zone: 'good', estimate: est(0.09, 'chip') };
  const classRow = { model: GEMMA, zone: 'fair', estimate: est(0.01) };
  const none = { model: QWEN36, zone: 'great', estimate: null };
  assert.deepEqual(
    [none, classRow, chipRow].sort(compareRows).map((r) => r.model),
    [GPT, GEMMA, QWEN36],
  );
  // The card's rows: the chip's row pays most, but a firm estimate leads; the rest by $/h.
  const top = (rows, serving = GEMMA) =>
    topRows(rows, { serving, hold: null, now: 0 }).rows.map((r) => r.model);
  assert.deepEqual(top([chipRow, none, classRow]), [GEMMA, GPT, QWEN36]);
  const third = { model: QWEN35, zone: 'quiet', estimate: est(0.004) };
  assert.deepEqual(top([chipRow, third, classRow]), [GEMMA, GPT, QWEN35]);
  // Without a firm estimate anywhere, rows go by $/h as before (a Mac whose rows are all the chip's).
  const twoChips = [
    { model: QWEN36, zone: 'fair', estimate: est(0.02, 'chip') },
    chipRow,
  ];
  assert.deepEqual(top(twoChips), [GPT, QWEN36]);
  assert.deepEqual(top([chipRow, none]), [GPT, QWEN36]);
  // A firm row that pays more keeps first place, whatever else.
  const rich = { model: QWEN35, zone: 'great', estimate: est(0.2) };
  assert.deepEqual(top([chipRow, classRow, rich]), [QWEN35, GPT, GEMMA]);
  // The sentence never leads with it, though it is in its good zone.
  const real = (model, role, pressure, source) => ({
    ...row(model, role, pressure, 0.43),
    zones: { ...zones(0.43), source },
  });
  const rows = [
    real(GPT, 'ranked', 1.2, 'chip'),
    real(GEMMA, 'serving', 0.1, 'class'),
  ];
  assert.equal(rows[0].zone, 'good');
  assert.equal(
    verdict(rows, null, label),
    'Gemma 4 26B is quiet: Load 0.1 (good from 0.43).',
  );
  // The same row from a class is named.
  rows[0].zones = { ...rows[0].zones, source: 'class' };
  assert.match(verdict(rows, null, label), /^GPT-OSS 20B is in its good zone/);
});

// -- What a bar is missing and why (1.61 A2), on the real file --------------------------------

const gapTexts = (zones) => zoneGaps(zones).map((g) => g.text);

test('gaps: the stripe says why, from the windows the row already has', () => {
  // Qwen 3.6 above 0.5: no windows in the file's zone days, in any class (the scope's example).
  assert.deepEqual(zoneGaps(realZones(QWEN36)), [
    {
      from: 0.5,
      to: 4,
      why: 'unseen',
      text: 'Load above 0.5: not seen lately',
    },
  ]);
  // Gemma above 1: 9, 5 and 3 windows in the three top bins, 12 needed.
  assert.deepEqual(gapTexts(realZones(GEMMA)), [
    'Load 1 to 1.5: only 9 of 12 readings',
    'Load 1.5 to 2: only 5 of 12 readings',
    'Load above 2: only 3 of 12 readings',
  ]);
  assert.deepEqual(
    zoneGaps(realZones(GEMMA)).map((g) => [g.from, g.to, g.why]),
    [
      [1, 1.5, 'few'],
      [1.5, 2, 'few'],
      [2, 4, 'few'],
    ],
  );
  // Both kinds in one stripe: the chip's Qwen 3.8 row has 4 windows at 0.75 to 1, none above.
  assert.deepEqual(
    gapTexts(realZones(QWEN38, 'M5 Pro|24', { typical: 0.0531 })),
    [
      'Load 0.75 to 1: only 4 of 12 readings',
      'Load above 1: not seen lately',
    ],
  );
  // The Oct 8 table keeps no counts: the reason says so without a number.
  assert.deepEqual(gapTexts(realZones(QWEN38)), [
    'Load above 1.5: not enough readings',
  ]);
  assert.deepEqual(gapTexts(realZones(QWEN359)), [
    'Load above 1: not enough readings',
  ]);
  // A same-chip row whose top bin has data has no stripe (GPT-OSS: 103 windows at 2 and above).
  assert.deepEqual(zoneGaps(realZones(GPT)), []);
});

test('gaps: neighbours with the same reason are one, a different count is another', () => {
  const z = (usd, windows) => ({
    kind: 'zones',
    fair: 0.25,
    good: 0.5,
    great: null,
    top: 0.5,
    source: 'class',
    cell: 'M5 Pro|48',
    usd,
    windows,
  });
  // Top 0.5 (bins 0 to 2 usable): 0.5 to 0.75 and 0.75 to 1 have 3 each, the rest none.
  const merged = zoneGaps(
    z(
      [0.01, 0.02, 0.05, null, null, null, null, null],
      [40, 40, 40, 3, 3, 0, 0, 0],
    ),
  );
  assert.deepEqual(
    merged.map((g) => [g.from, g.to, g.text]),
    [
      [0.5, 1, 'Load 0.5 to 1: only 3 of 12 readings'],
      [1, 4, 'Load above 1: not seen lately'],
    ],
  );
  // Different counts stay apart; unseen after a gap of "few" stays apart too.
  const apart = zoneGaps(
    z(
      [0.01, 0.02, 0.05, null, null, null, null, null],
      [40, 40, 40, 3, 4, 0, 5, 0],
    ),
  );
  assert.deepEqual(
    apart.map((g) => g.why),
    ['few', 'few', 'unseen', 'few', 'unseen'],
  );
});

test('gaps: a row with no zones at all is one calm line; own, starting and generic zones say what they know', () => {
  const none = zonesFor(QWEN359, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|24',
    table: zoneTable(realLive()),
  });
  assert.equal(none.kind, 'none');
  assert.deepEqual(zoneGaps(none), [
    { from: 0, to: 4, why: 'norow', text: NO_ROW_TEXT },
  ]);
  assert.equal(NO_ROW_TEXT, 'Too few Macs like yours run this model');
  // This Mac's own curve ends where it has run the model.
  const own = ownZones(curves.models[GEMMA], curves, TYPICAL);
  assert.equal(own.top, 2.25);
  assert.deepEqual(gapTexts(own), ['Load above 2.3: not seen on this Mac']);
  // Generic zones stop at 1.5.
  const generic = zonesFor(GEMMA, {
    curves: null,
    typical: null,
    cell: 'M5 Pro|24',
    table: zoneTable(realLive()),
  });
  assert.equal(generic.source, 'generic');
  assert.deepEqual(gapTexts(generic), ['Load above 1.5: not enough readings']);
  // Nothing missing: steady rows, a top at or past the bar's end, an open last bin.
  assert.deepEqual(zoneGaps({ ...generic, kind: 'steady' }), []);
  assert.deepEqual(zoneGaps({ ...generic, top: 4 }), []);
  assert.deepEqual(zoneGaps({ ...generic, top: null }), []);
  // Never a number that is not one.
  for (const g of [...zoneGaps(generic), ...zoneGaps(own), ...zoneGaps(none)])
    assert.doesNotMatch(g.text, /NaN|undefined|null/);
});

test('recent ratio: the estimates that mean "now" follow what the Mac was paid, up to 1.5 times', () => {
  const quiet = { ...curves, recent: { ratio: 0.2, hours: 2.5 } };
  assert.equal(recentRatio(quiet), 0.2);
  // Nothing recent, a bad number, or a busy night leaves the estimate alone.
  for (const c of [null, undefined, curves, { ...curves, recent: null }])
    assert.equal(recentRatio(c), 1);
  for (const ratio of [0, -1, NaN, 'x'])
    assert.equal(recentRatio({ ...curves, recent: { ratio, hours: 3 } }), 1);
  // A backend that sends only the lowering ratio (never above 1) is read as it is.
  assert.equal(recentRatio({ ...curves, recent: { ratio: 1, hours: 3 } }), 1);
  // The ring ratio may rise, to 1.5 and no further, and is what the rings use.
  const rich = { ...curves, recent: { ratio: 1, ring: 1.3, hours: 3 } };
  assert.equal(recentRatio(rich), 1.3);
  assert.equal(recentRatio({ ...curves, recent: { ratio: 1, ring: 4, hours: 3 } }), 1.5);
  assert.equal(recentRatio({ ...curves, recent: { ratio: 0.5, ring: 0.01, hours: 3 } }), 0.1);
  assert.equal(recentRatio({ ...curves, recent: { ratio: 0.5, ring: 'x', hours: 3 } }), 0.5);
  assert.equal(recentRatio({ ...curves, recent: { ratio: 0.01, hours: 3 } }), 0.1);
  const e = { usd: 0.08, basis: 'own', cell: null };
  assert.deepEqual(scaleEstimate(e, quiet), {
    usd: 0.016,
    basis: 'own',
    cell: null,
    ratio: 0.2,
  });
  assert.deepEqual(scaleEstimate(e, rich), {
    usd: 0.08 * 1.3,
    basis: 'own',
    cell: null,
    ratio: 1.3,
  });
  assert.equal(scaleEstimate(e, curves), e);
  assert.equal(scaleEstimate(null, quiet), null);
  assert.equal(scaleEstimate(e, null), e);
});

test('small-request waves: another model is priced on its own while the serving model is in one', () => {
  const gemma = 'gemma-4-26b-qat-4bit', nine = 'Qwen3.5-9B', oss = 'gpt-oss-20b';
  const wave = { serving: gemma, servingOn: true, models: { [gemma]: 0.05 } };
  const short = { ...curves, recent: { ratio: 0.2, ring: 0.2, hours: 3 }, waves: wave };
  // The serving model keeps what this Mac was paid, never above its own wave factor; a model in
  // no wave reads at its own level.
  assert.equal(estimateScale(short, gemma), 0.05);
  assert.equal(estimateScale(short, nine), 1);
  // A model also in a wave reads at its own factor.
  const both = { ...short, waves: { ...wave, models: { ...wave.models, [oss]: 0.4 } } };
  assert.equal(estimateScale(both, oss), 0.4);
  // The Mac paid as estimated: nothing to attribute, the others read as before (the ratio).
  const paid = { ...short, recent: { ratio: 1, ring: 1.2, hours: 3 } };
  assert.equal(estimateScale(paid, nine), 1.2);
  // ... though the serving model's wave still caps it (just back on it, its last hours elsewhere).
  assert.equal(estimateScale(paid, gemma), 0.05);
  // No wave on the serving model: the ratio as before, never above the other's own wave factor.
  const calm = { ...short, waves: { serving: gemma, servingOn: false, models: { [oss]: 0.3 } } };
  assert.equal(estimateScale(calm, nine), 0.2);
  assert.equal(estimateScale(calm, oss), 0.2);
  assert.equal(estimateScale({ ...calm, recent: { ratio: 1, hours: 3 } }, oss), 0.3);
  // No waves (an older backend), no model named: as before.
  assert.equal(estimateScale({ ...short, waves: null }, nine), 0.2);
  assert.equal(estimateScale(short), 0.2);
  const e = { usd: 0.03, basis: 'class', cell: 'M5 Pro|48' };
  assert.equal(scaleEstimate(e, short, nine), e);
  assert.deepEqual(scaleEstimate(e, short, gemma), { ...e, usd: 0.03 * 0.05, ratio: 0.05 });
});

test('small-request waves: payCurves.waves is read as sent, odd entries left out', () => {
  assert.equal(readWaves(null), null);
  assert.equal(readWaves({ serving: 'a' }), null);
  assert.deepEqual(
    readWaves({ serving: 'a', servingOn: true, models: { a: 0.1, b: 2, c: 0, d: 'x', e: 1 } }),
    { serving: 'a', servingOn: true, models: { a: 0.1, e: 1 } },
  );
  assert.deepEqual(readWaves({ serving: 3, servingOn: 'yes', models: {} }), {
    serving: null,
    servingOn: false,
    models: {},
  });
});

test('recent ratio: one plain sentence when pay per load is well under usual', () => {
  assert.equal(recentRatioText(curves), null);
  assert.equal(
    recentRatioText({ ...curves, recent: { ratio: 0.9, hours: 3 } }),
    null,
  );
  assert.equal(
    recentRatioText({ ...curves, recent: { ratio: 0.8, hours: 3 } }),
    'Right now each load pays about 80% of usual, and the rings include that.',
  );
  assert.equal(
    recentRatioText({ ...curves, recent: { ratio: 0.156, hours: 3 } }),
    'Right now each load pays about 16% of usual, and the rings include that.',
  );
  // Well over usual, from the ring ratio.
  assert.equal(
    recentRatioText({ ...curves, recent: { ratio: 1, ring: 1.2, hours: 3 } }),
    null,
  );
  assert.equal(
    recentRatioText({ ...curves, recent: { ratio: 1, ring: 1.3, hours: 3 } }),
    'Right now each load pays about 130% of usual, and the rings include that.',
  );
});

test('zones view reader keeps the recent ratio and drops a bad one', () => {
  const read = (recent) =>
    readZonesView({
      at: 1,
      currentModel: GEMMA,
      cell: 'M5 Pro|48',
      payCurves: { ...curves, recent },
    }).payCurves.recent;
  assert.deepEqual(read({ ratio: 0.3, hours: 2 }), { ratio: 0.3, hours: 2 });
  assert.deepEqual(read({ ratio: 0.3 }), { ratio: 0.3, hours: 0 });
  assert.deepEqual(read({ ratio: 1, ring: 1.3, hours: 2 }), {
    ratio: 1,
    ring: 1.3,
    hours: 2,
  });
  assert.deepEqual(read({ ratio: 1, ring: 0, hours: 2 }), { ratio: 1, hours: 2 });
  assert.equal(read({ ratio: 0 }), null);
  assert.equal(read({ ratio: 'x' }), null);
  assert.equal(read(null), null);
  assert.equal(read(undefined), null);
});

test('zones view reader keeps tiny jobs and drops a bad one', () => {
  const read = (tiny) => readZonesView({ at: 1, tiny }).tiny;
  assert.deepEqual(read({ jobs: 226, tiny: 189, share: 0.836, on: true }), {
    jobs: 226,
    tiny: 189,
    share: 0.836,
    on: true,
    baseUsd: 0,
  });
  assert.equal(read({ jobs: 1, tiny: 0, share: 0, baseUsd: 0.0215 }).baseUsd, 0.0215);
  assert.equal(read({ jobs: 1, tiny: 0, share: 0, baseUsd: -1 }).baseUsd, 0);
  assert.equal(read({ jobs: 10, tiny: 1, share: 0.1 }).on, false);
  assert.equal(read({ jobs: 10, tiny: 1, share: 2, on: true }), null);
  assert.equal(read({ jobs: -1, tiny: 0, share: 0, on: true }), null);
  assert.equal(read('x'), null);
  assert.equal(read(undefined), null);
});

test('past the loads this Mac has run, Macs like it fill the bar, faded (Andrew, Oct 28)', () => {
  // This Mac ran Gemma up to Load 0.3; Macs like it (Oct 8 table) up to 1.
  const short = {
    ...curves,
    models: {
      ...curves.models,
      [GEMMA]: { ...curves.models[GEMMA], maxPressure: 0.3 },
    },
  };
  const own = ownZones(short.models[GEMMA], short, TYPICAL);
  const z = zonesFor(GEMMA, {
    curves: short,
    typical: TYPICAL,
    cell: 'M5 Pro|48',
    table: OCT8,
  });
  // This Mac's own zones and word are unchanged; only `beyond` is added.
  for (const k of ['kind', 'source', 'fair', 'good', 'great', 'top'])
    assert.deepEqual(z[k], own[k], k);
  assert.equal(own.top, 0.3);
  const c = tableZones(GEMMA, 'M5 Pro|48', OCT8);
  assert.equal(c.top, 1);
  assert.equal(z.beyondCell, 'M5 Pro|48');
  assert.equal(z.beyond[0].from, 0.3);
  assert.equal(z.beyond.at(-1).to, 1);
  for (const s of z.beyond) assert.ok(s.to > s.from && s.from >= 0.3);
  // Each faded part is the class's zone at that load.
  const at = (p) =>
    zoneSegments(c).find((s) => s.from <= p && p < s.to)?.zone ?? null;
  for (const s of z.beyond) assert.equal(s.zone, at((s.from + s.to) / 2));
  // The stripe starts where Macs like it stop, and says so.
  const gaps = zoneGaps(z);
  assert.equal(gaps[0].from, 1);
  assert.match(gaps[0].text, /not seen on this Mac or Macs like it$/);
  // Where Macs like it stop before this Mac does (the full curve, to 2.25), nothing is added.
  const full = zonesFor(GEMMA, {
    curves,
    typical: TYPICAL,
    cell: 'M5 Pro|48',
    table: OCT8,
  });
  assert.equal(full.beyond, undefined);
  assert.match(zoneGaps(full)[0].text, /not seen on this Mac$/);
});
