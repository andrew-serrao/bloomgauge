// The Model demand card's words read off the row's own ≈$/h (lib/pay-zones.ts zonesOnPay,
// rowZonesOnPay). Andrew, Oct 26 2026: "gemma 4 26b at ~1 cent an hour as good". On his Mac the
// zones came from the own curve at last month's pay while the figure beside the word was that curve
// scaled by the last hours' pay (ratio 0.17), so Load 0.63 read Good beside ≈1.6¢/h against a Good
// level of 5.8¢/h. The numbers below are the read-only pull of his Mac that day (Mac app 1.64.1,
// combined build f8e1d830), except where a test says it is built.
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
  cardYardstick,
  rowEstimate,
  rowZonesOnPay,
  scaleEstimate,
  tableZones,
  yardstickLevels,
  zoneAt,
  zoneChipText,
  zonesFor,
  zonesOnPay,
  referenceTypical,
  stableZone,
  thresholdText,
} = await import('./pay-zones.ts');
const { ratio: standInRatio } = await import('./similar-class.ts');

const GEMMA = 'gemma-4-26b-qat-4bit';
const GPT = 'gpt-oss-20b';
const CELL = 'M5 Pro|48';

const curve = (over = {}) => ({
  level: 0.131845,
  exponent: 0.7972,
  factor: 1,
  hours: 532.48,
  periods: 1130,
  minPressure: 0.0596,
  maxPressure: 1.7968,
  ...over,
});
const curvesOf = (ratio, models = { [GEMMA]: curve() }, waves = null) => ({
  saturation: 2,
  floor: 0.01,
  models,
  recent: ratio == null ? null : { ratio, ring: ratio, hours: 2.37 },
  waves,
});
// This Mac's own warm hours over 7 days (Oct 26 20:02Z): Fair 2.6¢, Good 5.8¢, Great 10.2¢ an hour.
const MAC = { hours: 157, p50: 0.025646, p75: 0.058087, p90: 0.10185 };
const gemmaReference = (table) =>
  referenceTypical({
    reference: { hours: 35, usdPerHour: 0.004279, p25: 0.001905, p75: 0.009536 },
    cell: CELL,
    managerBar: null,
    table,
  });
const yardstick = (mac = MAC, table) => cardYardstick(mac, gemmaReference(table));

const WARM = 431.2;
const zonesOf = (model, curves, y, table) =>
  zonesFor(model, {
    curves,
    typical: y.typical,
    steps: y.steps,
    classRows: y.basis === 'mac' ? 'typical' : 'class',
    cell: CELL,
    ...(table ? { table } : {}),
  });
const onPay = ({
  model = GEMMA,
  curves,
  y = yardstick(),
  serving = true,
  at = null,
  warm = WARM,
  requests = null,
  table,
  zones = zonesOf(model, curves, y, table),
}) =>
  rowZonesOnPay({
    model,
    zones,
    curves,
    ...(table ? { table } : {}),
    cell: CELL,
    serving,
    at,
    warm,
    requests,
    yardstick: y,
  });
/** The row's figure at a Load, as the card computes it (`requests`: the requests behind the Load
 * when the card has them, else a Load of p is p requests per warm Mac, at least one). */
const figure = ({
  model = GEMMA,
  zones,
  curves,
  pressure,
  serving = true,
  warm = WARM,
  requests = null,
  table,
}) =>
  scaleEstimate(
    rowEstimate(
      model,
      zones,
      curves.models[model],
      curves,
      {
        serving,
        pressure,
        load: serving ? null : (requests ?? pressure * Math.max(warm, 1)),
        warm,
      },
      table,
      null,
      CELL,
    ),
    curves,
    model,
  )?.usd ?? null;
/** The word the figure earns against the levels. */
const wordOf = (usd, levels) =>
  usd == null
    ? null
    : usd >= levels.great
      ? 'great'
      : usd >= levels.good
        ? 'good'
        : usd >= levels.fair
          ? 'fair'
          : 'quiet';

test("Andrew's Gemma row: Load 0.63 beside ≈1.6¢/h is Quiet, not Good", () => {
  const curves = curvesOf(0.1686);
  const y = yardstick();
  const levels = yardstickLevels(y);
  assert.deepEqual(levels, { fair: 0.025646, good: 0.058087, great: 0.10185 });
  const before = zonesOf(GEMMA, curves, y);
  // The setup reproduces what he saw: the zones as built say Good at his Load now...
  assert.equal(zoneAt(0.633, before), 'good');
  const usd = figure({ zones: before, curves, pressure: 0.633 });
  // ...beside the ≈$0.016/h his card showed.
  assert.ok(Math.abs(usd - 0.01563) < 5e-5, String(usd));
  const after = onPay({ curves });
  assert.equal(zoneAt(0.633, after), 'quiet');
  // At today's pay Gemma needs about Load 1.19 for a usual hour and never gets to a good one
  // within the Loads this Mac has seen (its curve tops out at 0.21 $/h at 1.8).
  assert.ok(Math.abs(after.fair - 1.186) < 0.005, String(after.fair));
  assert.equal(after.good, null);
  assert.equal(after.great, null);
  assert.equal(after.top, before.top);
  assert.equal(after.source, 'own');
  assert.equal(thresholdText(after), `fair from 1.2, never good so far`);
  // The chip beside it: Quiet, as the figure says.
  const { zone } = stableZone(
    [
      { at: 0, pressure: 0.6 },
      { at: 240, pressure: 0.633 },
    ],
    after,
    240,
  );
  assert.equal(zoneChipText(zone, after), 'Quiet');
});

test('with no shortfall (ratio 1, no waves) the thresholds are the ones as built', () => {
  const curves = curvesOf(1);
  const before = zonesOf(GEMMA, curves, yardstick());
  const after = onPay({ curves });
  for (const k of ['fair', 'good', 'great'])
    assert.ok(
      Math.abs(after[k] - before[k]) < 1e-3,
      `${k}: ${before[k]} -> ${after[k]}`,
    );
  // No curve ratio at all reads as 1 too.
  const none = onPay({ curves: curvesOf(null) });
  assert.ok(Math.abs(none.good - before.good) < 1e-3);
});

test('a rich market (ratio 1.5) lowers the thresholds the same way the figure rises', () => {
  const before = zonesOf(GEMMA, curvesOf(1), yardstick());
  const after = onPay({ curves: curvesOf(1.5) });
  assert.ok(after.fair < before.fair);
  assert.ok(after.good < before.good);
  assert.ok(after.great < before.great);
});

test('the word is always the one the figure earns, at every Load, for an own curve', () => {
  for (const ratio of [0.1, 0.17, 0.4, 0.8, 1, 1.5]) {
    const curves = curvesOf(ratio);
    const y = yardstick();
    const levels = yardstickLevels(y);
    const zones = onPay({ curves, y });
    for (let p = 0.02; p < 1.79; p += 0.0137) {
      const usd = figure({ zones, curves, pressure: p });
      const want = wordOf(usd, levels);
      const got = zoneAt(p, zones);
      // Right at a threshold the walk may round either way.
      const near = [zones.fair, zones.good, zones.great].some(
        (t) => t != null && Math.abs(t - p) < 2e-3,
      );
      if (!near) assert.equal(got, want, `ratio ${ratio}, Load ${p}`);
    }
  }
});

test("another model's word reads its capped figure, not its own curve", () => {
  // GPT-OSS on a curve from a few busy hours reads far above what Macs like this one earn on it
  // (Oct 21); the card holds the figure to twice the class's and the word follows the held figure.
  const models = {
    [GEMMA]: curve(),
    [GPT]: curve({ level: 0.3, exponent: 0.6, hours: 80, periods: 120 }),
  };
  const curves = curvesOf(1, models);
  const y = yardstick();
  const levels = yardstick() && yardstickLevels(y);
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        'gpt-oss': {
          fair: null,
          good: null,
          great: null,
          top: 2,
          // Macs like this one earn 1.5¢/h at every Load.
          usd: [0.015, 0.015, 0.015, 0.015, 0.015, 0.015, 0.015, 0.015],
        },
      },
    },
  };
  const zones = zonesOf(GPT, curves, y, table);
  assert.equal(zones.source, 'own');
  const before = zoneAt(1, zones);
  // As built: the own curve (0.3 x 1.01^0.6 = 30¢/h) is Great at Load 1.
  assert.equal(before, 'great');
  const held = figure({
    model: GPT,
    zones,
    curves,
    pressure: 1,
    serving: false,
    table,
  });
  // The figure is held to 2 x 1.5¢.
  assert.ok(Math.abs(held - 0.03) < 1e-9, String(held));
  const after = onPay({ model: GPT, curves, y, serving: false, table });
  // 3¢/h is at most Fair beside Good 5.8¢ and Great 10.2¢.
  assert.equal(zoneAt(1, after), wordOf(held, levels));
  assert.equal(zoneAt(1, after), 'fair');
  assert.equal(after.good, null);
});

test('a figure that rises and falls again with Load: the word at the dot is the one the figure earns', () => {
  const levels = { fair: 0.025, good: 0.057, great: 0.1 };
  const zones = {
    kind: 'zones',
    fair: null,
    good: null,
    great: null,
    top: 2,
    source: 'own',
    cell: null,
  };
  // 1.5¢/h under Load 0.3, 3¢ from 0.3 to 0.8, 1.6¢ above.
  const payAt = (p) => (p < 0.3 ? 0.015 : p < 0.8 ? 0.03 : 0.016);
  // In the 3¢ stretch the figure earns Fair, from where that stretch begins.
  const inside = zonesOnPay(zones, payAt, levels, { at: 0.5 });
  assert.ok(Math.abs(inside.fair - 0.3) < 1e-3, String(inside.fair));
  assert.equal(inside.good, null);
  assert.equal(zoneAt(0.5, inside), 'fair');
  // Where it has fallen again, or has not yet risen, or with no reading: no Load to read from.
  for (const at of [0.2, 1.2, 1.9, null]) {
    const out = zonesOnPay(zones, payAt, levels, { at });
    assert.equal(out.fair, null, `at ${at}`);
    assert.equal(out.good, null, `at ${at}`);
    if (at != null) assert.equal(zoneAt(at, out), 'quiet', `at ${at}`);
  }
});

test('for a figure that only rises with Load the thresholds do not depend on where the dot is', () => {
  const levels = { fair: 0.025, good: 0.057, great: 0.09 };
  const zones = {
    kind: 'zones',
    fair: null,
    good: null,
    great: null,
    top: 2,
    source: 'own',
    cell: null,
  };
  const payAt = (p) => 0.05 * p;
  const base = zonesOnPay(zones, payAt, levels);
  assert.ok(Math.abs(base.fair - 0.5) < 1e-3, String(base.fair));
  assert.ok(Math.abs(base.good - 1.14) < 1e-3, String(base.good));
  assert.ok(Math.abs(base.great - 1.8) < 1e-3, String(base.great));
  for (const at of [0, 0.1, 0.499, 0.5, 0.9, 1.14, 1.5, 1.79, 1.81, 2, 7, null]) {
    const out = zonesOnPay(zones, payAt, levels, { at });
    for (const k of ['fair', 'good', 'great'])
      assert.ok(Math.abs(out[k] - base[k]) < 1e-3, `${k} at ${at}: ${out[k]}`);
  }
});

test("another model's class-capped figure that falls at busy Loads still reads right at the dot", () => {
  // GPT-OSS on this Mac's own curve (so own zones), held to twice what Macs like this one earn at
  // each Load, which is 2.4-4¢ up to Load 0.8 and falls to 1.2¢ above 1.5. Fair is 2.56¢.
  const models = {
    [GEMMA]: curve(),
    [GPT]: curve({ level: 0.3, exponent: 0.6, hours: 80, periods: 120 }),
  };
  const curves = curvesOf(1, models);
  const y = yardstick();
  const levels = yardstickLevels(y);
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        'gpt-oss': {
          fair: null,
          good: null,
          great: null,
          top: 2,
          usd: [0.012, 0.016, 0.02, 0.02, 0.012, 0.008, 0.006, 0.006],
        },
      },
    },
  };
  const zones = zonesOf(GPT, curves, y, table);
  assert.equal(zones.source, 'own');
  let earnedFair = 0;
  let quiet = 0;
  for (let at = 0.03; at < 1.79; at += 0.0211) {
    const out = onPay({ model: GPT, curves, y, serving: false, table, at });
    const usd = figure({
      model: GPT,
      zones,
      curves,
      pressure: at,
      serving: false,
      table,
    });
    const want = wordOf(usd, levels);
    const near = [out.fair, out.good, out.great].some(
      (t) => t != null && Math.abs(t - at) < 2e-3,
    );
    if (!near) assert.equal(zoneAt(at, out), want, `Load ${at}`);
    if (want === 'fair') earnedFair++;
    else quiet++;
  }
  // Both sides of the hump were walked.
  assert.ok(earnedFair > 10 && quiet > 10, `${earnedFair} / ${quiet}`);
});

test('a model this Mac does not serve, with no warm Mac and a request queued, is read at the Load it has', () => {
  // Lane 4's review of the combined build (Oct 26): one request queued on no warm Mac is a Load of
  // 1 (capacity_feed.py counts at least one warm Mac), priced at 1 / (0 + 1). Read as no requests
  // at all, the row had no figure at any Load and its words stayed as built: Great beside ≈0.3¢/h.
  const models = {
    [GEMMA]: curve(),
    [GPT]: curve({ level: 0.3, exponent: 0.6, hours: 80, periods: 120 }),
  };
  const curves = curvesOf(1, models);
  const y = yardstick();
  const levels = yardstickLevels(y);
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        'gpt-oss': {
          fair: null,
          good: null,
          great: null,
          top: 2,
          // Macs like this one earn 0.13¢/h from Load 1 up, and have no data below it.
          usd: [null, null, null, null, null, 0.0013, 0.0013, 0.0013],
        },
      },
    },
  };
  const zones = zonesOf(GPT, curves, y, table);
  assert.equal(zones.source, 'own');
  assert.equal(zoneAt(1, zones), 'great');
  const usd = figure({
    model: GPT,
    zones,
    curves,
    pressure: 1,
    serving: false,
    warm: 0,
    requests: 1,
    table,
  });
  // Held to twice the class's: 0.26¢/h.
  assert.ok(Math.abs(usd - 0.0026) < 1e-9, String(usd));
  // With the request count, and with only the Load (then a Load of 1 is one request).
  for (const requests of [1, null]) {
    const out = onPay({
      model: GPT,
      curves,
      y,
      serving: false,
      warm: 0,
      at: 1,
      requests,
      table,
    });
    assert.equal(zoneAt(1, out), wordOf(usd, levels), `requests ${requests}`);
    assert.equal(zoneAt(1, out), 'quiet', `requests ${requests}`);
  }
});

test("the figure at the dot is the card's even when its requests are not its Load times the warm Macs", () => {
  // The card's Load is the Manager's median of the last five minutes and the requests beside it a
  // three-minute mean, so a Load of 0.74 on 431 warm Macs can come with 340 requests (0.787 a
  // Mac). The card prices the row at 340 / 432.2: a bin up from where Load x warm Macs would.
  const models = {
    [GEMMA]: curve(),
    [GPT]: curve({ level: 0.3, exponent: 0.6, hours: 80, periods: 120 }),
  };
  const curves = curvesOf(1, models);
  const y = yardstick();
  const levels = yardstickLevels(y);
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        'gpt-oss': {
          fair: null,
          good: null,
          great: null,
          top: 2,
          usd: [0.012, 0.016, 0.02, 0.02, 0.012, 0.008, 0.006, 0.006],
        },
      },
    },
  };
  const zones = zonesOf(GPT, curves, y, table);
  const at = 0.74;
  const requests = 340;
  const card = figure({
    model: GPT,
    zones,
    curves,
    pressure: at,
    serving: false,
    requests,
    table,
  });
  assert.ok(Math.abs(card - 0.024) < 1e-9, String(card));
  assert.equal(wordOf(card, levels), 'quiet');
  // Priced at Load x warm Macs it would have been 4¢/h, Fair.
  const naive = figure({
    model: GPT,
    zones,
    curves,
    pressure: at,
    serving: false,
    table,
  });
  assert.equal(wordOf(naive, levels), 'fair');
  const out = onPay({ model: GPT, curves, y, serving: false, at, requests, table });
  assert.equal(zoneAt(at, out), 'quiet');
  // Without the requests it can only fall back on Load x warm Macs, and reads the dearer bin.
  const without = onPay({ model: GPT, curves, y, serving: false, at, table });
  assert.equal(zoneAt(at, without), 'fair');
  // No requests in the last minutes beside a Load above 0, or requests beside a Load of 0: they
  // say nothing of how many requests a Load is, so the fallback stands (and nothing divides by 0).
  for (const odd of [{ at, requests: 0 }, { at: 0, requests: 5 }]) {
    const out = onPay({ model: GPT, curves, y, serving: false, table, ...odd });
    const base = onPay({
      model: GPT,
      curves,
      y,
      serving: false,
      table,
      at: odd.at,
    });
    assert.deepEqual(out, base, JSON.stringify(odd));
  }
});

test('a class row (bins) crosses at the bin edge where its scaled figure passes the level', () => {
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        gemma: {
          fair: 0.25,
          good: 0.5,
          great: 1,
          top: 2,
          // A bin starts at 0, 0.1, 0.25, 0.5, 0.75, 1, 1.5 and 2.
          usd: [0.004, 0.015, 0.03, 0.06, 0.07, 0.12, 0.14, 0.16],
        },
      },
    },
  };
  const y = yardstick();
  const levels = yardstickLevels(y);
  // No own curve for it, so the class row stands.
  const curves = curvesOf(0.5, {});
  const zones = zonesOf(GEMMA, curves, y, table);
  assert.equal(zones.source, 'class');
  const after = onPay({ curves, y, table, serving: true });
  // Half the bin means: Fair (2.56¢) from the 0.75 bin (7¢ x 0.5 = 3.5¢)... the 0.5 bin is 3¢ >=
  // 2.56 too, so Fair from 0.5; Good (5.8¢) from the 1 bin (12¢ x 0.5 = 6¢); Great (10.2¢) never.
  assert.ok(Math.abs(after.fair - 0.5) < 1e-3, String(after.fair));
  assert.ok(Math.abs(after.good - 1) < 1e-3, String(after.good));
  assert.equal(after.great, null);
  for (const p of [0.05, 0.3, 0.6, 0.9, 1.2, 1.9]) {
    const usd = figure({ zones, curves, pressure: p, table });
    assert.equal(zoneAt(p, after), wordOf(usd, levels), `Load ${p}`);
  }
});

test('a Load with no figure does not count against a threshold', () => {
  const levels = { fair: 0.01, good: 0.02, great: 0.04 };
  const zones = {
    kind: 'zones',
    fair: null,
    good: null,
    great: null,
    top: 1,
    source: 'class',
    cell: CELL,
  };
  // Nothing under Load 0.3 and between 0.6 and 0.7; 2¢ from Load 0.3 up (apart from the gap).
  const payAt = (p) => (p < 0.3 || (p > 0.6 && p < 0.7) ? null : 0.02);
  const out = zonesOnPay(zones, payAt, levels);
  assert.ok(Math.abs(out.fair - 0.3) < 1e-3, String(out.fair));
  assert.ok(Math.abs(out.good - 0.3) < 1e-3, String(out.good));
  assert.equal(out.great, null);
});

test('rows with no figure, steady rows and a missing yardstick are left as built', () => {
  const curves = curvesOf(0.2);
  const y = yardstick();
  // A cautious starting estimate has no $/h.
  const generic = {
    kind: 'zones',
    fair: 0.125,
    good: 0.25,
    great: null,
    top: 1.5,
    source: 'generic',
    cell: null,
  };
  assert.equal(
    rowZonesOnPay({
      model: GEMMA,
      zones: generic,
      curves,
      cell: CELL,
      serving: true,
      warm: WARM,
      yardstick: y,
    }),
    generic,
  );
  const steady = { ...generic, kind: 'steady', source: 'class' };
  assert.equal(zonesOnPay(steady, () => 0.5, yardstickLevels(y)), steady);
  const own = zonesOf(GEMMA, curves, y);
  assert.equal(zonesOnPay(own, () => 0.5, null), own);
  // A model this Mac does not serve with no warm count has no figure to read.
  assert.equal(
    rowZonesOnPay({
      model: GEMMA,
      zones: own,
      curves,
      cell: CELL,
      serving: false,
      warm: null,
      yardstick: y,
    }),
    own,
  );
  // No yardstick to read against: as built.
  const none = cardYardstick(null, {
    usdPerHour: null,
    basis: null,
    p25: null,
    p75: null,
  });
  assert.equal(yardstickLevels(none), null);
  assert.equal(
    rowZonesOnPay({
      model: GEMMA,
      zones: own,
      curves,
      cell: CELL,
      serving: true,
      warm: WARM,
      yardstick: none,
    }),
    own,
  );
});

test('a row that never reaches Fair says Low pay, or Not enough data when it stands on few hours', () => {
  const y = yardstick();
  const thick = onPay({
    curves: curvesOf(0.02, { [GEMMA]: curve({ hours: 400 }) }),
    y,
  });
  assert.equal(thick.fair, null);
  assert.equal(thick.good, null);
  assert.equal(zoneChipText('quiet', thick), 'Low pay');
  const thin = onPay({
    curves: curvesOf(0.02, { [GEMMA]: curve({ hours: 12, periods: 30 }) }),
    y,
  });
  assert.equal(thin.fair, null);
  assert.equal(thin.unsure, 'thin');
  assert.equal(zoneChipText('quiet', thin), 'Not enough data');
});

test('zones that had no Fair as built (unsure) are read again from the figure', () => {
  const y = yardstick();
  const curves = curvesOf(1.5, { [GEMMA]: curve({ hours: 12, periods: 30 }) });
  const zones = { ...zonesOf(GEMMA, curves, y), fair: null, unsure: 'thin' };
  const out = onPay({ curves, y, zones });
  assert.notEqual(out.fair, null);
  assert.equal(out.unsure, undefined);
});

test("on Gemma's usual (a new Mac) a stand-in class's row is its scaled figure against the printed levels", () => {
  // Fewer than 24 warm hours: the yardstick is Gemma's usual x 0.5 / 1 / 2.
  const y = cardYardstick(null, {
    usdPerHour: 0.03,
    basis: 'class',
    p25: null,
    p75: null,
  });
  assert.equal(y.basis, 'gemma');
  const base = yardstickLevels(y);
  assert.deepEqual(base, { fair: 0.015, good: 0.03, great: 0.06 });
  const usd = [0.004, 0.015, 0.03, 0.06, 0.07, 0.12, 0.14, 0.16];
  const table = {
    'M4 Max|64': {
      typical: 0.03,
      models: { gemma: { fair: 0.25, good: 0.5, great: 1, top: 2, usd } },
    },
  };
  const zones = {
    kind: 'zones',
    fair: 0.25,
    good: 0.5,
    great: 1,
    top: 2,
    source: 'similar',
    cell: 'M4 Max|64',
    for: 'M3 Max|64',
    from: 'table',
    usd,
  };
  const k = standInRatio('M3 Max|64', 'M4 Max|64');
  assert.ok(k > 0 && k < 0.9, `a slower Mac than its stand-in: ${k}`);
  const curves = curvesOf(null, {});
  const out = rowZonesOnPay({
    model: GEMMA,
    zones,
    curves,
    table,
    cell: 'M3 Max|64',
    serving: true,
    warm: WARM,
    yardstick: y,
  });
  assert.equal(out.source, 'similar');
  // Its figure is the bin x the ratio and the levels are the ones the card prints (no ratio on
  // them): the word is the figure shown against the levels shown.
  const scaled = { fair: base.fair * k, good: base.good * k, great: base.great * k };
  let differs = 0;
  for (const p of [0.05, 0.12, 0.3, 0.6, 0.8, 1.2, 1.7]) {
    const figureNow = scaleEstimate(
      rowEstimate(GEMMA, zones, undefined, curves, { serving: true, pressure: p, load: null, warm: WARM }, table, null, 'M3 Max|64'),
      curves,
      GEMMA,
    ).usd;
    assert.equal(zoneAt(p, out), wordOf(figureNow, base), `Load ${p}`);
    if (wordOf(figureNow, base) !== wordOf(figureNow, scaled)) differs++;
  }
  // Levels scaled by the ratio would have called some of those Loads something more generous.
  assert.ok(differs > 0);
});

test('tableZones as built are unchanged by the new functions (the Autopilot advice mirror reads them)', () => {
  // zonesOnPay is only the card's last step: tableZones and zonesFor keep returning their rows.
  const table = {
    [CELL]: {
      typical: 0.03,
      models: {
        gemma: {
          fair: 0.25,
          good: 0.5,
          great: 1,
          top: 2,
          usd: [0.004, 0.015, 0.03, 0.06, 0.07, 0.12, 0.14, 0.16],
        },
      },
    },
  };
  const z = tableZones(GEMMA, CELL, table);
  assert.deepEqual([z.fair, z.good, z.great], [0.25, 0.5, 1]);
});

// Coordination audit, Oct 27: with expected pay (#126) the row prints that number, so the word,
// the bar and "good from" read figure(load) = expected x curve(load) / curve(Load now), against
// the owner's levels (#128). Unset levels: no words.
const MINE = { fair: 0.02, good: 0.05, great: 0.1 };
const mineYardstick = (mine = MINE) =>
  cardYardstick(MAC, gemmaReference(), { mine });

test('with expected pay the word at the dot is that pay against the owner levels', () => {
  const curves = curvesOf(0.1686);
  const y = mineYardstick();
  assert.equal(y.basis, 'mine');
  assert.deepEqual(yardstickLevels(y), MINE);
  const zones = zonesOf(GEMMA, curves, y);
  const at = 0.633;
  const row = (expected) =>
    rowZonesOnPay({
      model: GEMMA,
      zones,
      curves,
      cell: CELL,
      serving: true,
      at,
      warm: WARM,
      yardstick: y,
      expected,
    });
  // Gemma at 1¢/h: Quiet, whatever the curve said.
  assert.equal(zoneAt(at, row(0.01)), 'quiet');
  for (const [usd, word] of [
    [0.03, 'fair'],
    [0.06, 'good'],
    [0.2, 'great'],
  ])
    assert.equal(zoneAt(at, row(usd)), word, String(usd));
  // Across Loads the figure keeps the curve's shape, scaled to the expected pay at the dot.
  const curveAt = (p) => figure({ zones, curves, pressure: p });
  const expected = 0.03;
  const shaped = row(expected);
  for (let p = 0; p <= (shaped.top ?? 2); p += 0.05) {
    const usd = (expected * curveAt(p)) / curveAt(at);
    const want = wordOf(usd, MINE);
    // Away from a crossing, the zone at each Load is the word its shaped figure earns.
    if (Object.values(MINE).every((l) => Math.abs(usd - l) / l > 0.05))
      assert.equal(zoneAt(p, shaped), want, `Load ${p.toFixed(2)}`);
  }
});

test('with expected pay and no curve at the dot, the figure is flat at the expected pay', () => {
  const curves = curvesOf(1);
  const y = mineYardstick();
  const zones = zonesOf(GEMMA, curves, y);
  const row = rowZonesOnPay({
    model: GEMMA,
    zones,
    curves,
    cell: CELL,
    serving: true,
    at: null,
    warm: WARM,
    yardstick: y,
    expected: 0.06,
  });
  // Good everywhere on the bar, never Great.
  assert.equal(zoneAt(0.01, row), 'good');
  assert.equal(zoneAt(1.5, row), 'good');
  assert.equal(row.great, null);
});

test('with no levels set the row is left as built (the card then shows no words)', () => {
  const curves = curvesOf(0.1686);
  const y = cardYardstick(MAC, gemmaReference(), { mine: null });
  assert.equal(y.basis, 'unset');
  const zones = zonesOf(GEMMA, curves, y);
  const row = rowZonesOnPay({
    model: GEMMA,
    zones,
    curves,
    cell: CELL,
    serving: true,
    at: 0.633,
    warm: WARM,
    yardstick: y,
    expected: 0.06,
  });
  assert.equal(row, zones);
});
