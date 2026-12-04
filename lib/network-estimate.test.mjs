import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import fs from 'node:fs';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      [
        './macs-like-yours',
        './earnings-outlook',
        './optimizer-response',
        './model-usd-ranges',
        './similar-class',
        './pay-zones',
        './pay-zone-table',
      ].includes(specifier)
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  badgeText,
  capacityEstimate,
  curvePay,
  NO_ESTIMATE,
  CANT_RUN,
  estimateLabel,
  forecastEstimate,
  historyEstimate,
  levelRowFor,
  levelRowText,
  NETWORK_PAY_MIN_HOURS,
  networkDemandDetail,
  networkDemandLine,
  networkEstimate,
  networkPayDetail,
  nextHourCell,
  networkPayLine,
  networkRateText,
  NONE_LOADED,
  noPayText,
  ownHistory,
  readBins,
  readStartingCurve,
  sourceText,
  viewZoneTable,
} = await import('./network-estimate.ts');
const { MODEL_USD_RANGES } = await import('./model-usd-ranges.ts');
const { PAY_ZONE_TABLE, PAY_ZONE_TABLE_RANGE } =
  await import('./pay-zone-table.ts');
const { rowEstimate, tableZones } = await import('./pay-zones.ts');
const { ratio: standInRatio } = await import('./similar-class.ts');
const { forecastReading } = await import('./earnings-outlook.ts');

const money = (n) =>
  n >= 0.1 ? `$${n.toFixed(2)}` : `$${Number(n.toPrecision(2))}`;
const num = (n, d = 0) =>
  n == null ? '—' : n.toLocaleString('en-US', { maximumFractionDigits: d });

// A Saturday mid-morning, the hour Andrew looked (Oct 3); slots are whole hours.
const now = 1791036000 + 1800;
const hourStart = (t) => Math.floor(t / 3600) * 3600;
const HOURS = 168;
const start = hourStart(now) - (HOURS - 1) * 3600;
const series = (f) => Array.from({ length: HOURS }, (_, i) => f(i));
const recent = (n, value) => series((i) => (i >= HOURS - n ? value : null));
const viewModel = (over = {}) => ({
  id: 'EigenLabs/Qwen3.8-27B-4bit-mtp',
  fits: true,
  why: null,
  priced: true,
  cls: 'M5 Pro|48',
  publishedHours: 40,
  macs: recent(40, 4),
  reqH: recent(40, 30),
  reqMed: recent(40, 20),
  zero: recent(40, 0.2),
  usdH: recent(40, 0.029),
  usdNext: recent(40, 0.025),
  pressure: recent(40, 0.2),
  warm: recent(40, 100),
  local: series(() => 0),
  pressureNow: 0.97,
  pressureNowAt: now - 20,
  pressureNowSource: 'live',
  own: [],
  ...over,
});
const view = (models, over = {}) => ({
  status: 'ok',
  at: now,
  cell: 'M5 Pro|48',
  chip: 'M5 Pro',
  memoryGB: 48,
  hosted: {
    ready: true,
    generatedAt: now - 3600,
    fetchedAt: now - 3000,
    error: null,
    triedAt: now - 3000,
    nextTry: now + 600,
  },
  local: { used: true, since: now - 86400, hours: 24 },
  catalog: true,
  start,
  hours: HOURS,
  currentModel: 'gemma-4-26b-qat-4bit',
  standIn: null,
  multi: null,
  models,
  ...over,
});
// The collector's networkDemand: the demand scan's reading and its 30-day usual level.
const scan = {
  observedAt: now - 40,
  active: 121.6,
  queued: 0,
  warm: 118,
  pressure: 1.03,
  usualPressure: 0.19,
  usualScope: 'daytype_hour',
  usualDays: 7,
};
const forecast = (over = {}) => ({
  state: 'unavailable',
  origin: now,
  issuedAt: now - 10,
  targetEnd: now + 3600,
  validUntil: now + 3600,
  refreshAfter: now + 290,
  usd: null,
  usdPerHour: null,
  basis: 'unavailable',
  reason: 'Not enough recent complete same-model paid history.',
  reasonCodes: ['insufficient_dates', 'old_paid_history'],
  support: { completedHours: 6, distinctDates: 1 },
  ...over,
});
const outlookModel = (over = {}) => ({
  model: 'EigenLabs/Qwen3.8-27B-4bit-mtp',
  serving: false,
  eligible: true,
  signalAt: now - 40,
  totalWarmHours: 20,
  pairedWarmHours: 10,
  current: {},
  bands: [],
  forecast: forecast(),
  networkDemand: scan,
  ...over,
});

// A poll snapshot shaped like lib/model-usd-ranges.ts, optionally with pressure bins.
const EDGES = [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2];
const row = (low, high, windows = 300, macs = 5) => ({
  low,
  high,
  mean: (low + high) / 2,
  median: (low + high) / 2,
  windows,
  macs,
  paid: 0.8,
});
/** A row with pressure bins: `bins` maps a bin index to [low, high] (others empty). */
const binned = (low, high, bins = {}) => ({
  ...row(low, high),
  bins: EDGES.map((_, i) =>
    bins[i] ? row(bins[i][0], bins[i][1], bins[i][2] ?? 40) : null,
  ),
});
const poll = (models) => ({
  built: 'test',
  period: 'Sep 30–Oct 3',
  edges: EDGES,
  models,
});
const empty = poll({});
// No class rows: the poll's bins alone (the card's rows come before them, E0).
const NOROWS = {};
// The shipped table minus M5 Pro 48 GB's Qwen3.6 row: the Oct 25–Oct 26 table has one (its pay since
// the tiny-request flood stopped), so the tests of the stand-in step (M4 Pro 48 GB's row for it,
// scaled) read this copy.
const NO_Q36 = {
  ...PAY_ZONE_TABLE,
  'M5 Pro|48': {
    ...PAY_ZONE_TABLE['M5 Pro|48'],
    models: Object.fromEntries(
      Object.entries(PAY_ZONE_TABLE['M5 Pro|48'].models).filter(
        ([key]) => key !== 'qwen3.6',
      ),
    ),
  },
};
// The Sep 30–Oct 8 table, kept as a fixture: these examples need an M5 Pro 48 class row for
// Qwen3.8 at 1–1.5 and for Qwen3.6, which the Oct 1–Oct 20 table (M5 rows since Darkbloom 0.9.22
// only) does not have.
const OCT8 = JSON.parse(
  fs.readFileSync(
    new URL(
      '../native/pay_zone_table_sep30_oct8_fixture.json',
      import.meta.url,
    ),
  ),
).classes;
const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const QWEN35 = 'qwen3.5-35b-a3b';
// A model no table has: the flat chain alone.
const TEST = 'test-model';
const near = (a, b) => Math.abs(a - b) < 1e-12;

test('a figure under a cent an hour reads "under $0.01", not "$0.00–$0.00034"', () => {
  const m = outlookModel();
  const p = poll({
    [QWEN]: {
      'M5 Pro|48': binned(0.0002, 0.0006, { 5: [0, 0.00034] }),
    },
  });
  const e = forecastEstimate(m, view([viewModel()]), now, false, p, NOROWS);
  assert.equal(e.pay.source, 'poll-bin');
  assert.equal(networkRateText(e, money), 'under $0.01');
  assert.match(networkPayLine(e.pay, money), /: under \$0\.01\/hr$/);
});

test('by demand level first: Macs like yours with it loaded, at today’s demand, the bin’s spread as the range', () => {
  const m = outlookModel();
  assert.equal(forecastReading(m, now).rate, null);
  // Demand now 1.03 per warm Mac: the 1–1.5 bin, its mean and its p25–p75.
  const p = poll({
    [QWEN]: {
      'M5 Pro|48': binned(0.001, 0.2, { 4: [0.08, 0.12], 5: [0.13, 0.25] }),
    },
  });
  const e = forecastEstimate(m, view([viewModel()]), now, false, p, NOROWS);
  assert.equal(e.pay.source, 'poll-bin');
  assert.equal(e.pay.who, 'like');
  assert.equal(e.pay.rough, false);
  assert.ok(near(e.pay.usd, 0.19));
  assert.deepEqual(e.pay.range, [0.13, 0.25]);
  assert.deepEqual(e.pay.bin, [1, 1.5]);
  assert.equal(networkRateText(e, money), '$0.13–$0.25');
  assert.equal(badgeText(e.pay), 'Network estimate');
  assert.equal(
    networkPayLine(e.pay, money),
    'Macs like yours with it loaded, at today’s demand (1.03 per warm Mac): about $0.19/hr',
  );
  assert.equal(
    estimateLabel(e.pay),
    'Network estimate from Macs like yours with it loaded, at today’s demand (1.03 per warm Mac), Oct 1–Oct 20, scaled to the pay since Oct 25, not this Mac’s forecast',
  );
  assert.match(
    networkPayDetail(e.pay, 'Qwen3.8 27B MTP', money, num),
    /^M5 Pro 48 GB Macs with Qwen3\.8 27B MTP loaded made about \$0\.19 per hour each when network demand was 1–1\.5 requests per warm Mac \(Oct 1–Oct 20, scaled to the pay since Oct 25; the middle half of 10-minute windows \$0\.13–\$0\.25\)\. Only Macs with it loaded count; their time with no requests counts as \$0\./,
  );
  // Demand line and this Mac's own reading are unchanged.
  assert.equal(
    networkDemandLine(e.demand, num),
    'Network demand now 1.03 per warm Mac, usually 0.19',
  );
  assert.equal(forecastReading(m, now).label, 'More local evidence needed');
  // No reading now: the usual level for this time (0.19: its bin has no poll data, so the card's
  // class row there: $0.009/h in the Sep 30–Oct 8 table).
  const usual = networkEstimate(
    QWEN,
    { ...scan, observedAt: now - 900 },
    view([viewModel({ pressureNowAt: now - 900 })]),
    now,
    false,
    { poll: p, table: OCT8 },
  );
  assert.deepEqual(usual.pay.at, { kind: 'usual', pressure: 0.19, high: null });
  assert.equal(usual.pay.source, 'class-bin');
  assert.match(
    networkPayLine(usual.pay, money),
    /^Macs like yours with it loaded, at the usual demand for this time \(0\.19 per warm Mac\): under \$0\.01\/hr$/,
  );
});

test('without poll bins: the Model demand card’s class row at that demand (rowEstimate), neighbours as the range', () => {
  const v = view([viewModel()]);
  const e = networkEstimate(QWEN, scan, v, now, false, {
    poll: empty,
    table: OCT8,
  });
  assert.equal(e.pay.source, 'class-bin');
  const usd = OCT8['M5 Pro|48'].models['qwen3.8'].usd;
  const zones = tableZones(QWEN, 'M5 Pro|48', OCT8);
  assert.ok(
    near(
      e.pay.usd,
      rowEstimate(
        QWEN,
        zones,
        undefined,
        null,
        {
          serving: false,
          pressure: 1.03,
          load: null,
          warm: null,
        },
        OCT8,
      ).usd,
    ),
  );
  const r = readBins(usd, { kind: 'now', pressure: 1.03, high: null });
  assert.deepEqual(e.pay.range, r.range);
  assert.equal(r.nearest, false);
  assert.equal(
    sourceText(e.pay),
    `Macs like yours with it loaded, at today’s demand (1.03 per warm Mac), ${PAY_ZONE_TABLE_RANGE}`,
  );
  // The hosted network view's rows win where they have as many bins: "up to 31 days".
  const live = view([viewModel()], {
    classZones: {
      generatedAt: now - 3600,
      classes: {
        'M5 Pro|48': {
          typical: 0.08,
          typicalWindows: 400,
          models: {
            [QWEN]: EDGES.map((_, i) => [40, 0.02 * (i + 1)]),
          },
        },
      },
    },
  });
  const fromLive = networkEstimate(QWEN, scan, live, now, false, {
    poll: empty,
  });
  assert.equal(fromLive.pay.from, 'network');
  assert.ok(near(fromLive.pay.usd, 0.12)); // bin 5 (1–1.5)
  assert.deepEqual(
    fromLive.pay.range.map((x) => Math.round(x * 1e6) / 1e6),
    [0.1, 0.14],
  );
  assert.match(sourceText(fromLive.pay), /, up to 31 days$/);
  assert.ok(
    viewZoneTable(live)['M5 Pro|48'].models['qwen3.8'].from === 'network',
  );
});

test('E0: the card’s class row comes before the poll’s bin, so one model at one load reads the same here and on the Model demand card', () => {
  // The poll says $0.19 at 1.03 (the 1–1.5 bin); the class rows say something else.
  const p = poll({
    [QWEN]: { 'M5 Pro|48': binned(0.001, 0.2, { 5: [0.13, 0.25] }) },
  });
  const tile = (table) => {
    const zones = tableZones(QWEN, 'M5 Pro|48', table);
    return rowEstimate(
      QWEN,
      zones,
      undefined,
      null,
      { serving: false, pressure: 1.03, load: null, warm: null },
      table,
    ).usd;
  };
  // The hosted network view's zones: $0.12 in the 1–1.5 bin.
  const live = view([viewModel()], {
    classZones: {
      generatedAt: now - 3600,
      classes: {
        'M5 Pro|48': {
          typical: 0.08,
          typicalWindows: 400,
          models: { [QWEN]: EDGES.map((_, i) => [40, 0.02 * (i + 1)]) },
        },
      },
    },
  });
  const fromLive = networkEstimate(QWEN, scan, live, now, false, { poll: p });
  assert.equal(fromLive.pay.source, 'class-bin');
  assert.equal(fromLive.pay.from, 'network');
  assert.ok(near(fromLive.pay.usd, 0.12));
  assert.ok(near(fromLive.pay.usd, tile(viewZoneTable(live))));
  // No hosted row: the static table's (here the Sep 30–Oct 8 one), still before the poll's.
  const fromTable = networkEstimate(
    QWEN,
    scan,
    view([viewModel()]),
    now,
    false,
    {
      poll: p,
      table: OCT8,
    },
  );
  assert.equal(fromTable.pay.source, 'class-bin');
  assert.equal(fromTable.pay.from, 'table');
  assert.ok(near(fromTable.pay.usd, tile(OCT8)));
  assert.ok(!near(fromTable.pay.usd, 0.19));
  // The poll's bin is what is left for a class the card has no row for.
  const left = networkEstimate(QWEN, scan, view([viewModel()]), now, false, {
    poll: p,
    table: NOROWS,
  });
  assert.equal(left.pay.source, 'poll-bin');
  assert.ok(near(left.pay.usd, 0.19));
  // The same for the next steps down: a stand-in class's card row before the poll's stand-in bin.
  const Q9 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'; // M5 Pro 48 GB has no row for it, M4 Pro 48 GB does
  const standIn = (table) =>
    networkEstimate(
      Q9,
      { ...scan, pressure: 0.3 },
      view([viewModel({ id: Q9 })]),
      now,
      false,
      {
        table,
        poll: poll({
          [Q9]: { 'M4 Pro|48': binned(0.01, 0.1, { 2: [0.1, 0.2] }) },
        }),
      },
    );
  assert.equal(standIn(NO_Q36).pay.source, 'similar-bin');
  assert.equal(standIn(NO_Q36).pay.from, 'table');
  assert.equal(standIn(NOROWS).pay.source, 'poll-bin');
  assert.equal(standIn(NOROWS).pay.who, 'similar');
  // Historical demand reads the same order (the same chain at a band).
  const band = historyEstimate(
    outlookModel(),
    '2',
    view([viewModel()]),
    now,
    false,
    p,
    OCT8,
  );
  assert.equal(band.pay.source, 'class-bin');
  const bandPoll = historyEstimate(
    outlookModel(),
    '2',
    view([viewModel()]),
    now,
    false,
    p,
    NOROWS,
  );
  assert.equal(bandPoll.pay.source, 'poll-bin');
  // The Network history box and the Manager’s rule curves list the same row, in the same order.
  const box = levelRowFor(QWEN, live, p);
  assert.equal(box.from, 'network');
  assert.equal(levelRowFor(QWEN, view([viewModel()]), p, OCT8).from, 'table');
  assert.equal(levelRowFor(QWEN, view([viewModel()]), p, NOROWS).from, 'poll');
  const q9poll = poll({
    [Q9]: { 'M4 Pro|48': binned(0.01, 0.1, { 2: [0.1, 0.2] }) },
  });
  assert.equal(
    levelRowFor(Q9, view([viewModel({ id: Q9 })]), q9poll).from,
    'table',
  );
  assert.equal(
    levelRowFor(Q9, view([viewModel({ id: Q9 })]), q9poll, NOROWS).from,
    'poll',
  );
});

test('a demand level with no data reads the nearest level that has some (one side only), and says so', () => {
  const usd = [null, 0.01, 0.03, 0.14, 0.15, 0.18, null, null];
  const r = readBins(usd, { kind: 'now', pressure: 1.6, high: null });
  assert.equal(r.nearest, true);
  assert.deepEqual(r.bin, [1, 1.5]);
  assert.equal(r.usd, 0.18);
  assert.deepEqual(r.range, [0.15, 0.18]);
  // Data on both sides: read between them (Strategy Lab, Oct 3), across the gap 0.75–1.
  const gap = [null, null, null, 0.1, null, 0.2, null, null];
  const g = readBins(gap, { kind: 'now', pressure: 0.95, high: null });
  assert.equal(g.nearest, false);
  assert.ok(near(g.usd, 0.1 + 0.1 * 0.8));
  assert.deepEqual(g.bin, [0.75, 1]);
  assert.deepEqual(g.between, [
    [0.5, 0.75],
    [1, 1.5],
  ]);
  assert.deepEqual(g.range, [0.1, 0.2]);
  assert.ok(
    near(readBins(gap, { kind: 'now', pressure: 0.8, high: null }).usd, 0.12),
  );
  // Two levels away: nothing (the flat figures take over).
  assert.equal(readBins(usd, { kind: 'now', pressure: 2.5, high: null }), null);
  // A band spans its bins: 0.5–1 is 0.5–0.75 and 0.75–1.
  const band = readBins(usd, { kind: 'band', pressure: 0.5, high: 1 });
  assert.ok(near(band.usd, 0.145));
  assert.deepEqual(band.range, [0.14, 0.15]);
  assert.deepEqual(band.bin, [0.5, 1]);
  const p = poll({
    [QWEN]: { 'M5 Pro|48': binned(0, 0.2, { 5: [0.13, 0.25] }) },
  });
  const e = networkEstimate(
    QWEN,
    { ...scan, pressure: 1.6 },
    view([viewModel()]),
    now,
    false,
    { poll: p, table: NOROWS },
  );
  assert.equal(e.pay.nearest, true);
  assert.equal(
    networkPayLine(e.pay, money),
    'Macs like yours with it loaded, at today’s demand (1.6 per warm Mac; nearest level with data: 1–1.5): about $0.19/hr',
  );
  assert.match(
    networkPayDetail(e.pay, 'Qwen3.8', money, num),
    /There were too few readings at 1\.6, so this is the nearest level with data\./,
  );
});

test('similar class next (scaled to this Mac), then all Macs, each by demand level', () => {
  // No row for this class: the poll's similar class (the app's stand-in rule), scaled.
  const p = poll({
    [QWEN35]: {
      'M4 Pro|48': binned(0.01, 0.1, { 5: [0.1, 0.2] }),
      all: binned(0.03, 0.09, { 5: [0.05, 0.07] }),
    },
  });
  const e = networkEstimate(
    QWEN35,
    scan,
    view([viewModel({ id: QWEN35 })]),
    now,
    false,
    { poll: p },
  );
  assert.equal(e.pay.source, 'poll-bin');
  assert.equal(e.pay.who, 'similar');
  assert.equal(e.pay.cls, 'M4 Pro|48');
  assert.equal(e.pay.rough, true);
  // choose() rounds the memory-speed ratio to 4 places, as the stand-in label shows it.
  const k = Math.round(standInRatio('M5 Pro|48', 'M4 Pro|48') * 1e4) / 1e4;
  assert.ok(near(e.pay.usd, 0.15 * k));
  assert.ok(near(e.pay.range[1], 0.2 * k));
  assert.equal(
    networkPayLine(e.pay, money),
    `Similar M4 Pro 48 GB Macs with it loaded, at today’s demand (1.03 per warm Mac): about ${money(0.15 * k)}/hr`,
  );
  // Without poll bins: the card's stand-in row (M4 Pro 48 GB has one), scaled, x0.6–1.7. Qwen3.6:
  // M5 Pro 48 GB has no row in NO_Q36.
  const Q9 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';
  const z = networkEstimate(
    Q9,
    { ...scan, pressure: 0.2 },
    view([viewModel({ id: Q9 })]),
    now,
    false,
    { poll: empty, table: NO_Q36 },
  );
  assert.equal(z.pay.source, 'similar-bin');
  assert.equal(z.pay.cls, 'M4 Pro|48');
  assert.equal(badgeText(z.pay), 'Rough estimate');
  const usd = PAY_ZONE_TABLE['M4 Pro|48'].models['qwen3.6'].usd;
  const r = readBins(usd, { kind: 'now', pressure: 0.2, high: null });
  const kz = standInRatio('M5 Pro|48', 'M4 Pro|48'); // the card's rowEstimate scaling
  assert.ok(near(z.pay.range[0], r.range[0] * kz * 0.6));
  assert.ok(near(z.pay.range[1], r.range[1] * kz * 1.7));
  assert.ok(z.pay.usd > 0);
  // All Macs: a model only the poll's 'all' row has.
  const all = networkEstimate(TEST, scan, view([]), now, false, {
    poll: poll({ [TEST]: { all: binned(0.03, 0.09, { 5: [0.05, 0.07] }) } }),
  });
  assert.equal(all.pay.who, 'all');
  assert.equal(badgeText(all.pay), 'Rough estimate');
  assert.equal(
    networkPayLine(all.pay, money),
    'Macs on the network with it loaded, at today’s demand (1.03 per warm Mac): about $0.06/hr',
  );
  assert.match(
    networkPayDetail(all.pay, 'Test', money, num),
    /only a rough guide\.$/,
  );
});

test('enough local evidence: this Mac’s forecast stays, with no estimate', () => {
  const m = outlookModel({
    model: 'gemma-4-26b-qat-4bit',
    serving: true,
    forecast: forecast({
      state: 'estimate',
      usd: 0.096,
      usdPerHour: 0.096,
      basis: 'completed_hour_history',
      reasonCodes: ['no_fresh_complete_paid_window'],
      support: { completedHours: 181, distinctDates: 25 },
    }),
  });
  const v = view([viewModel({ id: 'gemma-4-26b-qat-4bit' })]);
  assert.equal(forecastEstimate(m, v, now), null);
  const r = forecastReading(m, now);
  assert.equal(r.rate, 0.096);
  assert.equal(r.label, 'Historical hourly baseline');
});

test('nothing known from any source: nothing new shows and the current text stays', () => {
  const m = outlookModel({ model: 'unknown-model', networkDemand: undefined });
  assert.equal(forecastEstimate(m, null, now), null);
  assert.equal(forecastEstimate(m, view([]), now, false, empty), null);
  assert.equal(networkRateText(null, money), null);
  assert.equal(forecastReading(m, now).label, 'More local evidence needed');
  const old = outlookModel({
    model: 'gpt-oss-20b',
    networkDemand: undefined,
    forecast: forecast({
      reasonCodes: ['old_paid_history', 'unavailable_or_stale_demand'],
      support: { completedHours: 7, distinctDates: 3 },
    }),
  });
  assert.equal(forecastEstimate(old, null, now, false, empty), null);
  assert.equal(
    forecastReading(old, now).label,
    'No complete hour on this Mac in the last 7 days',
  );
  // Demand alone (no $ anywhere): the estimate says so rather than a bare dash.
  const e = networkEstimate('unknown-model', scan, null, now, false, {
    poll: empty,
  });
  assert.equal(e.pay, null);
  assert.equal(e.noPay, 'none');
  assert.equal(e.demand.now, 1.03);
});

test('a pay epoch cuts the flat network average and the labels say since when', async () => {
  const { sinceDay } = await import('./macs-like-yours.ts');
  const epoch = hourStart(now) - 24 * 3600;
  // 15 older hours at the old pay, then 25 hours at a tenth of it.
  const usdH = series((i) =>
    i >= HOURS - 40 ? (i >= HOURS - 25 ? 0.02 : 0.2) : null,
  );
  const vm = viewModel({ id: TEST, usdH, publishedHours: 40 });
  const flat = (v) =>
    networkEstimate(TEST, scan, v, now, false, { poll: empty }).pay;
  const whole = flat(view([vm]));
  assert.equal(whole.since, null);
  assert.ok(Math.abs(whole.usd - 0.0875) < 1e-9);
  assert.equal(
    sourceText(whole),
    'Macs like yours, last 7 days, average over all demand levels',
  );
  const cut = flat(view([vm], { payEpoch: epoch }));
  assert.equal(cut.source, 'class');
  assert.equal(cut.since, epoch);
  assert.ok(Math.abs(cut.usd - 0.02) < 1e-9);
  assert.equal(
    sourceText(cut),
    `Macs like yours, since ${sinceDay(epoch)}, average over all demand levels`,
  );
  const detail = networkPayDetail(cut, 'Test', money, num);
  assert.match(detail, new RegExp(`each since ${sinceDay(epoch)} \\(`));
  assert.doesNotMatch(detail, /last 7 days/);
});

test('no figures by demand level: the flat chain, each said to be an average over all demand levels', () => {
  const cell = 'M5 Pro|48';
  const vm = (over = {}) => viewModel({ id: TEST, ...over });
  const thin = vm({
    usdH: recent(NETWORK_PAY_MIN_HOURS - 1, 0.5),
    publishedHours: NETWORK_PAY_MIN_HOURS - 1,
  });
  const none = vm({ publishedHours: 0, usdH: series(() => null) });
  const at = (v, p, extras = {}) =>
    networkEstimate(TEST, scan, v, now, false, { poll: p, ...extras }).pay;
  // The network view's 7-day average for Macs like yours.
  const cls = at(view([vm()]), empty);
  assert.equal(cls.source, 'class');
  assert.equal(
    networkPayLine(cls, money),
    'Macs like yours, average over all demand levels: about $0.029/hr',
  );
  assert.equal(
    sourceText(cls),
    'Macs like yours, last 7 days, average over all demand levels',
  );
  assert.match(
    networkPayDetail(cls, 'Test', money, num),
    /That is an average over all demand levels: there are no figures by demand level for Test yet\.$/,
  );
  // Under the view's 20-hour floor, this Mac's class in the poll.
  const classPoll = at(
    view([thin]),
    poll({ [TEST]: { [cell]: row(0.04, 0.11), all: row(0.1, 0.2) } }),
  );
  assert.equal(classPoll.source, 'class-poll');
  assert.deepEqual(classPoll.range, [0.04, 0.11]);
  assert.equal(
    networkPayLine(classPoll, money),
    'Macs like yours, average over all demand levels: $0.04–$0.11/hr',
  );
  // A similar class, scaled.
  const similar = at(
    view([none]),
    poll({ [TEST]: { 'M5 Max|64': row(0.1, 0.2), all: row(0.1, 0.2) } }),
  );
  assert.equal(similar.source, 'similar-poll');
  assert.equal(
    sourceText(similar),
    'similar M5 Max 64 GB Macs, Oct 1–Oct 20, scaled to the pay since Oct 25, average over all demand levels',
  );
  // All Macs.
  const all = at(null, poll({ [TEST]: { all: row(0.12, 0.18) } }));
  assert.equal(all.source, 'all-poll');
  assert.equal(
    networkPayLine(all, money),
    'All Macs on the network, Oct 1–Oct 20, scaled to the pay since Oct 25, average over all demand levels: $0.12–$0.18/hr',
  );
  // The starting curve at today's demand; over a band, across it.
  const curve = {
    level: 0.08,
    exponent: 0.5,
    range: [0.6, 1.2],
    sameHardware: true,
  };
  const c = at(null, empty, { curve });
  const v = 0.08 * (1.03 + 0.01) ** 0.5;
  assert.equal(c.source, 'curve');
  // demand_curves.predict's spread: spans the estimate (0.6, 1.2 -> 0.6, 1.2), measured on other
  // Macs of this class (x0.7, x1.3).
  assert.ok(near(c.range[0], v * 0.6 * 0.7) && near(c.range[1], v * 1.2 * 1.3));
  assert.equal(sourceText(c), 'Macs like yours');
  const band = at(null, empty, {
    curve,
    at: { kind: 'band', pressure: 0.25, high: 0.5 },
  });
  assert.ok(near(band.range[0], 0.08 * 0.26 ** 0.5 * 0.6 * 0.7));
  assert.ok(near(band.range[1], 0.08 * 0.51 ** 0.5 * 1.2 * 1.3));
  // This Mac's own older hours, dated.
  const asOf = Date.UTC(2026, 8, 18, 17) / 1000;
  const own = at(null, empty, {
    own: { usd: 0.02, hours: 7, asOf, complete: true },
  });
  assert.equal(own.source, 'own-old');
  assert.deepEqual(own.range, [0.01, 0.03]);
  assert.equal(sourceText(own), 'this Mac’s older paid hours, last Sep 18');
  // Last: the poll's thin row.
  const few = at(null, poll({ [TEST]: { 'all-thin': row(0, 0.0258, 43, 2) } }));
  assert.equal(few.source, 'thin-poll');
  assert.equal(
    networkPayLine(few, money),
    'A few Macs on the network, Oct 1–Oct 20, scaled to the pay since Oct 25, average over all demand levels: $0–$0.026/hr',
  );
});

test('a model that can’t run on this Mac says so instead of a dash', () => {
  const nofit = { id: QWEN, fits: false, why: 'memory' };
  const e = networkEstimate(QWEN, scan, view([nofit]), now);
  assert.equal(e.pay, null);
  assert.equal(e.noPay, 'no-fit');
  assert.equal(e.why, 'memory');
  assert.equal(CANT_RUN, 'Can’t run on this Mac');
  assert.equal(networkEstimate(QWEN, null, view([nofit]), now).noPay, 'no-fit');
});

test('a flat stand-in class’s figure is a range, and says whose it is', () => {
  const vm = viewModel({
    id: TEST,
    cls: 'M4 Pro|48',
    standIn: true,
    usdH: recent(45, 0.021),
    publishedHours: 45,
  });
  const v = view([vm], {
    standIn: {
      cell: 'M4 Pro|48',
      for: 'M5 Pro|48',
      step: 1,
      ratio: 1.12,
      low: 0.6,
      high: 1.7,
      label: 'Estimated from M4 Pro 48 GB Macs',
      ownData: true,
    },
  });
  const e = networkEstimate(TEST, null, v, now, false, { poll: empty });
  assert.equal(e.pay.source, 'stand-in');
  assert.equal(networkRateText(e, money), '$0.013–$0.036');
  assert.equal(
    networkPayLine(e.pay, money),
    'Estimated from similar M4 Pro 48 GB Macs, average over all demand levels: $0.013–$0.036/hr',
  );
  const fallback = viewModel({
    id: TEST,
    cls: 'M5 Pro|all',
    fallback: true,
    pressureNow: null,
  });
  assert.equal(
    networkPayLine(
      networkEstimate(TEST, null, view([fallback]), now, false, { poll: empty })
        .pay,
      money,
    ),
    'M5 Pro Macs of any memory, average over all demand levels: about $0.029/hr',
  );
});

test('this Mac’s older history: complete hours first, else paired warm time; curves read safely', () => {
  const h = {
    basis: 'completed_warm_hours',
    usdPerWarmHour: 0.023,
    observedHours: 7,
    asOf: 1789707600,
    isForecast: false,
  };
  assert.deepEqual(
    ownHistory(outlookModel({ forecast: forecast({ historicalFallback: h }) })),
    { usd: 0.023, hours: 7, asOf: 1789707600, complete: true },
  );
  const band = (hours, usd, asOf) => ({ hours, usd, asOf });
  const bands = ownHistory(
    outlookModel({
      forecast: forecast({ historicalFallback: { ...h, observedHours: 0 } }),
      bands: [band(4, 0.2, 100), band(4, 0.6, 200), band(0, 0, null)],
    }),
  );
  assert.deepEqual(bands, { usd: 0.1, hours: 8, asOf: 200, complete: false });
  assert.equal(ownHistory(outlookModel({ bands: [band(0.2, 0.01, 5)] })), null);
  assert.equal(readStartingCurve(null), null);
  assert.equal(readStartingCurve({ level: -1, exponent: 0.5 }), null);
  assert.deepEqual(
    readStartingCurve({ level: 0.08, exponent: 0.5, range: [2, 1] }),
    {
      level: 0.08,
      exponent: 0.5,
      range: null,
      sameHardware: false,
      thin: false,
      paysRarely: false,
      macs: null,
      days: null,
      span: null,
    },
  );
});

test('the bundled snapshot has pressure bins and covers every model Andrew’s Mac offers', () => {
  assert.deepEqual(MODEL_USD_RANGES.edges, EDGES);
  assert.ok(MODEL_USD_RANGES.models[QWEN]['M5 Pro|48'].bins.length === 8);
  for (const id of [
    QWEN,
    'gpt-oss-20b',
    'nvidia-nemotron-3.5-lightning',
    'qwen3.5-35b-a3b',
    'Qwen3.5-9B',
    'qwen3.6-35b-a3b-vl-mtp-mxfp8',
    'ternary-bonsai-2-27b',
  ]) {
    // No view and no demand: the flat figures alone still give every model a $.
    assert.ok(networkEstimate(id, null, null, now)?.pay, id);
    // With today's demand and this Mac's class: a figure for every one too.
    assert.ok(
      networkEstimate(id, scan, view([viewModel({ id })]), now)?.pay,
      id,
    );
  }
  // Bonsai 9B has negligible demand (Oct 16): only its few-Macs row, marked thin.
  assert.equal(
    networkEstimate('EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit', null, null, now)
      .pay.source,
    'thin-poll',
  );
  // Nemotron has enough windows since the Oct 16 poll for a network-wide row.
  assert.equal(
    networkEstimate('nvidia-nemotron-3.5-lightning', null, null, now).pay
      .source,
    'all-poll',
  );
  assert.equal(
    MODEL_USD_RANGES.period,
    'Oct 1–Oct 20, scaled to the pay since Oct 25',
  );
});

test('the Network history box shows the same sources by demand level', () => {
  const p = poll({
    [QWEN]: { 'M5 Pro|48': binned(0, 0.2, { 1: [0, 0.01], 5: [0.13, 0.25] }) },
  });
  const r = levelRowFor(QWEN, view([viewModel()]), p, NOROWS);
  assert.equal(r.from, 'poll');
  assert.deepEqual(
    r.bins.map((b) => [b.low, b.high, b.range]),
    [
      [0.1, 0.25, [0, 0.01]],
      [1, 1.5, [0.13, 0.25]],
    ],
  );
  assert.equal(
    levelRowText(r, p),
    'M5 Pro 48 GB Macs with it loaded, Sep 30–Oct 3, list price',
  );
  const z = levelRowFor(QWEN, view([viewModel()]), empty, OCT8);
  assert.equal(z.from, 'table');
  assert.equal(
    z.bins.every((b) => b.range === null),
    true,
  );
  assert.equal(levelRowFor(TEST, view([]), empty), null);
});

test('demand: an old scan reading falls back to the live view; stale shows no "now"', () => {
  const old = { ...scan, observedAt: now - 120 };
  const e = networkEstimate(viewModel().id, old, view([viewModel()]), now);
  assert.equal(e.demand.now, 0.97);
  assert.equal(e.demand.active, null);
  assert.equal(
    networkDemandDetail(e.demand, num, false),
    'Network demand now: 0.97 requests waiting or running per warm Mac. Usually 0.19 at this hour (7-day median).',
  );
  // The view read a few seconds after the page's clock was set still counts as now.
  const later = viewModel({ pressureNowAt: now + 8 });
  assert.equal(
    networkEstimate(later.id, old, view([later]), now).demand.now,
    0.97,
  );
  // The view's reading is old too: the usual level only.
  const quiet = viewModel({ pressureNowAt: now - 600 });
  const e2 = networkEstimate(quiet.id, old, view([quiet]), now);
  assert.equal(e2.demand.now, null);
  assert.equal(e2.demand.spike, false);
  assert.equal(
    networkDemandLine(e2.demand, num),
    'Network demand now unknown, usually 0.19',
  );
  // A stale report never shows a reading as now.
  assert.equal(
    networkEstimate(viewModel().id, scan, view([viewModel()]), now, true).demand
      .now,
    null,
  );
});

test('no demand reads as none, a trickle as under 0.01', () => {
  const zero = { ...scan, pressure: 0, active: 0, usualPressure: 0.02 };
  const e = networkEstimate(viewModel().id, zero, null, now);
  assert.equal(
    networkDemandLine(e.demand, num),
    'Network demand now: none, usually 0.02',
  );
  assert.equal(
    networkDemandDetail(e.demand, num, true),
    'Network demand now: none (0 active, 0 queued, 118 warm Macs). Usually 0.02 at this hour (7-day median).',
  );
  const trickle = { ...scan, pressure: 0.004, usualPressure: 0 };
  assert.equal(
    networkDemandLine(networkEstimate('m', trickle, null, now).demand, num),
    'Network demand now under 0.01 per warm Mac, usually none',
  );
});

test('usual level: the scan’s 30-day level first, else the view’s 7-day median this hour', () => {
  const learning = {
    ...scan,
    usualPressure: null,
    usualScope: null,
    usualDays: 0,
  };
  // Three days of readings at this hour of day in the view.
  const pressure = series((i) => {
    const at = start + i * 3600;
    return at < hourStart(now) &&
      new Date(at * 1000).getHours() === new Date(now * 1000).getHours()
      ? 0.4
      : null;
  });
  const vm = viewModel({ pressure });
  const e = networkEstimate(vm.id, learning, view([vm]), now);
  assert.equal(e.demand.usual, 0.4);
  assert.equal(e.demand.usualBasis, 'week_hour');
  assert.match(
    networkDemandDetail(e.demand, num, false),
    /Usually 0\.4 at this hour \(7-day median\)\./,
  );
  const all = { ...scan, usualScope: 'all_hours' };
  assert.match(
    networkDemandDetail(
      networkEstimate(vm.id, all, null, now).demand,
      num,
      false,
    ),
    /Usually 0\.19 across all hours \(last 30 days\)\./,
  );
  // No usual level anywhere: none is invented.
  const e3 = networkEstimate(vm.id, learning, view([viewModel()]), now);
  assert.equal(e3.demand.usual, null);
  assert.equal(
    networkDemandLine(e3.demand, num),
    'Network demand now 1.03 per warm Mac',
  );
});

test('Historical demand: a figure where this Mac has none, read at that demand level', () => {
  const v = view([viewModel()]);
  const p = poll({
    [QWEN]: {
      'M5 Pro|48': binned(0, 0.2, { 3: [0.09, 0.19], 4: [0.1, 0.2] }),
    },
  });
  const m = outlookModel();
  // Each model's current demand: today's (1.03, the 1–1.5 bin: empty here, so nearest 0.75–1).
  const cur = historyEstimate(m, 'current', v, now, false, p, NOROWS);
  assert.equal(cur.pay.at.kind, 'now');
  assert.deepEqual(cur.pay.bin, [0.75, 1]);
  assert.equal(cur.pay.nearest, true);
  // The 0.5–1 band: both of its bins, the range across their p25–p75.
  const band = historyEstimate(m, '2', v, now, false, p, NOROWS);
  assert.deepEqual(band.pay.at, { kind: 'band', pressure: 0.5, high: 1 });
  assert.deepEqual(band.pay.bin, [0.5, 1]);
  assert.deepEqual(band.pay.range, [0.09, 0.2]);
  assert.equal(band.pay.nearest, false);
  assert.equal(
    estimateLabel(band.pay, { history: true }),
    'Network estimate from Macs like yours with it loaded, at 0.5–1 load/warm, Oct 1–Oct 20, scaled to the pay since Oct 25, not this Mac’s history',
  );
  // This Mac's own figure at a band stays, with no estimate.
  const own = (i) => ({
    low: [0, 0.25, 0.5, 1, 2, 4, 8][i],
    high: [0.25, 0.5, 1, 2, 4, 8, null][i],
    hours: 5,
    days: 3,
    minutes: 300,
    asOf: now - 3600,
    usd: 0.5,
    paidJobs: 300,
    usdPerHour: 0.1,
    blocks: 8,
    quality: 'repeated',
    excludedThinHours: 0,
  });
  const served = outlookModel({ bands: [0, 1, 2, 3, 4, 5, 6].map(own) });
  assert.equal(historyEstimate(served, '2', v, now, false, p, NOROWS), null);
  assert.ok(historyEstimate(served, 'current', v, now, false, p, NOROWS));
});

// -- Loaded Macs only (Andrew, Oct 3) -------------------------------------------------------

/** A view whose class rows come from the network, with the site's method for TEST's row. */
const liveView = (models, method, over = {}) =>
  view(models, {
    classZones: {
      generatedAt: now - 3600,
      classes: {
        'M5 Pro|48': {
          typical: 0.08,
          typicalWindows: 400,
          models: { [TEST]: EDGES.map((_, i) => [40, 0.02 * (i + 1)]) },
          ...(method ? { methods: { [TEST]: method } } : {}),
        },
      },
    },
    ...over,
  });

test('by demand level, a network row still counted the older way is never used (Andrew, Oct 6)', () => {
  const at = (method) =>
    networkEstimate(
      TEST,
      scan,
      liveView([viewModel({ id: TEST })], method),
      now,
      false,
      {
        poll: empty,
      },
    ).pay;
  // Oct 6: a 'legacy' Qwen 3.5 9B row read ~$0.19/hr, 10x Gemma. Never a class-bin from it: the
  // 7-day average (no method said here) stands instead, and nothing says "without it loaded".
  const older = at('legacy');
  assert.equal(older.source, 'class');
  assert.notEqual(older.from, 'network');
  for (const text of [
    networkPayLine(older, money),
    sourceText(older),
    networkPayDetail(older, 'Test', money, num),
  ])
    assert.doesNotMatch(text, /without it loaded|offering Test made/);
  // A row the site counts the loaded way, or one that doesn't say (an older file): as before.
  for (const method of ['loaded', null]) {
    const p = at(method);
    assert.equal(p.source, 'class-bin');
    assert.equal(p.method, method);
    assert.match(
      networkPayLine(p, money),
      /^Macs like yours with it loaded, at today’s demand/,
    );
    assert.match(
      networkPayDetail(p, 'Test', money, num),
      /^M5 Pro 48 GB Macs with Test loaded made .* Only Macs with it loaded count; their time with no requests counts as \$0\./,
    );
  }
  // The poll and the static table count only Macs with it loaded.
  const p = poll({
    [QWEN]: { 'M5 Pro|48': binned(0.001, 0.2, { 5: [0.13, 0.25] }) },
  });
  assert.equal(
    networkEstimate(QWEN, scan, view([viewModel()]), now, false, { poll: p })
      .pay.method,
    'loaded',
  );
  assert.equal(
    networkEstimate(QWEN, scan, view([viewModel()]), now, false, {
      poll: empty,
      table: OCT8,
    }).pay.method,
    'loaded',
  );
  // The Network history box: no row from it either.
  assert.equal(
    levelRowFor(TEST, liveView([viewModel({ id: TEST })], 'legacy'), empty),
    null,
  );
  assert.equal(
    levelRowText(
      levelRowFor(TEST, liveView([viewModel({ id: TEST })], 'loaded'), empty),
    ),
    'M5 Pro 48 GB Macs with it loaded, up to 31 days, list price',
  );
});

test('the 7-day average counts only hours from Macs with it loaded', () => {
  const methods = (loaded) =>
    series((i) =>
      i < HOURS - 40 ? null : i >= HOURS - loaded ? 'loaded' : 'legacy',
    );
  const est = (method, usdH) =>
    networkEstimate(
      TEST,
      scan,
      view([
        viewModel({
          id: TEST,
          ...(usdH ? { usdH } : {}),
          ...(method ? { method } : {}),
        }),
      ]),
      now,
      false,
      {
        poll: empty,
      },
    );
  // All 40 hours the older way: no figure (not "including ones without it loaded").
  const older = est(methods(0));
  assert.equal(older.pay, null);
  assert.equal(older.noPay, 'none');
  // 5 loaded hours: under the 20-hour floor, so none either.
  assert.equal(est(methods(5)).pay, null);
  // 25 loaded hours at $0.03, 15 older ones at $0.3: only the loaded hours count.
  const usdH = series((i) =>
    i < HOURS - 40 ? null : i >= HOURS - 25 ? 0.03 : 0.3,
  );
  const mixed = est(methods(25), usdH).pay;
  assert.equal(mixed.source, 'class');
  assert.equal(mixed.method, 'loaded');
  assert.equal(mixed.hours, 25);
  assert.equal(
    networkPayLine(mixed, money),
    'Macs like yours with it loaded, average over all demand levels: about $0.03/hr',
  );
  assert.match(
    networkPayDetail(mixed, 'Test', money, num),
    /\(25 hours of network data\), at list price\. Only Macs with it loaded count;/,
  );
  const loaded = est(methods(40)).pay;
  assert.equal(loaded.method, 'loaded');
  assert.equal(
    networkPayLine(loaded, money),
    'Macs like yours with it loaded, average over all demand levels: about $0.029/hr',
  );
  // An older file: no method, the text as before.
  const plain = est(null).pay;
  assert.equal(plain.method, null);
  assert.equal(
    networkPayLine(plain, money),
    'Macs like yours, average over all demand levels: about $0.029/hr',
  );
});

test('no Macs like yours with the model loaded: no $0 figure, it says so', () => {
  const zero = viewModel({
    id: TEST,
    usdH: recent(40, 0),
    usdNext: recent(40, 0),
    method: recent(40, 'legacy'),
  });
  const share0 = {
    loaded: { firstHour: now - 7200, share: { 'M5 Pro|48': 0 } },
  };
  // The site's loaded share for the class is 0: neither the 7-day average nor a network class row
  // is used, and with nothing else the estimate says none are loaded.
  for (const v of [view([zero], share0), liveView([zero], 'legacy', share0)]) {
    const e = networkEstimate(TEST, scan, v, now, false, { poll: empty });
    assert.equal(e.pay, null);
    assert.equal(e.noPay, 'none-loaded');
    assert.equal(noPayText(e), 'No Macs like yours have this model loaded');
    assert.equal(levelRowFor(TEST, v, empty), null);
  }
  assert.equal(NONE_LOADED, 'No Macs like yours have this model loaded');
  // Another source (all Macs in the poll): shown, and the detail says none here have it loaded.
  const e = networkEstimate(TEST, scan, view([zero], share0), now, false, {
    poll: poll({ [TEST]: { all: row(0.01, 0.03) } }),
  });
  assert.equal(e.pay.source, 'all-poll');
  assert.equal(e.pay.noneLoaded, true);
  assert.match(
    networkPayDetail(e.pay, 'Test', money, num),
    /^No Macs like yours have this model loaded\. All Macs running Test alone made/,
  );
  // BloomGauge's own readings: no other Mac had it loaded in the last hours (share unknown).
  const own = viewModel({
    ...zero,
    local: series((i) => (i >= HOURS - 24 ? 1 : 0)),
    loadedMacs: series((i) => (i >= HOURS - 5 ? 0 : null)),
  });
  assert.equal(
    networkEstimate(TEST, scan, view([own]), now, false, { poll: empty }).noPay,
    'none-loaded',
  );
  // One Mac with it loaded: the figure stands (hours of unknown method, as an older file).
  const some = viewModel({
    ...own,
    method: undefined,
    loadedMacs: series((i) =>
      i >= HOURS - 5 ? (i === HOURS - 1 ? 1 : 0) : null,
    ),
  });
  assert.equal(
    networkEstimate(TEST, scan, view([some]), now, false, { poll: empty }).pay
      .source,
    'class',
  );
  // A share for the class above 0: as before, from the hours counted the loaded way.
  const share40 = {
    loaded: { firstHour: null, share: { 'M5 Pro|48': 0.4 } },
  };
  const fine = networkEstimate(
    TEST,
    scan,
    view([{ ...zero, method: recent(40, 'loaded') }], share40),
    now,
    false,
    { poll: empty },
  );
  assert.equal(fine.pay.source, 'class');
  assert.equal(fine.pay.noneLoaded, undefined);
  // ...but never from hours the site still counts the older way (Andrew, Oct 6).
  assert.equal(
    networkEstimate(TEST, scan, view([zero], share40), now, false, {
      poll: empty,
    }).pay,
    null,
  );
});

// -- Starting estimates (b52, Andrew Oct 3: use them wherever a Mac has little history) ---------

const startCurve = (over = {}) => ({
  level: 0.08,
  exponent: 0.5,
  range: [0.6, 1.2],
  sameHardware: true,
  thin: false,
  paysRarely: false,
  macs: 40,
  days: null,
  span: null,
  ...over,
});

test('starting curve fields are read safely: thin, Macs and the demand it was measured at', () => {
  const c = readStartingCurve({
    level: 0.08,
    exponent: 0.5,
    range: [0.6, 1.2],
    sameHardware: true,
    thin: true,
    macs: 12,
    pressureSpan: [0.05, 1.4],
    source: 'public',
    levelCI: [0.07, 0.09],
  });
  assert.deepEqual(
    [c.thin, c.macs, c.span, c.sameHardware],
    [true, 12, [0.05, 1.4], true],
  );
  // Malformed optional fields are dropped, never the curve; an unclear thin flag reads as thin.
  const odd = readStartingCurve({
    level: 0.08,
    exponent: 0.5,
    thin: 'yes',
    macs: -3,
    pressureSpan: [2, 1],
  });
  assert.deepEqual([odd.thin, odd.macs, odd.span], [true, null, null]);
  assert.equal(readStartingCurve({ level: 0.08, exponent: 0.5 }).thin, false);
});

test('little history: this class’s starting curve comes right after its own bins, before other classes and flat figures', () => {
  const m = outlookModel({ model: TEST });
  // No bins for this class; a similar class and all Macs have them, and so does the flat class
  // figure: this class's starting curve still comes first.
  const p = poll({
    [TEST]: {
      'M5 Max|64': binned(0.1, 0.2, { 5: [0.1, 0.2] }),
      all: binned(0.1, 0.2, { 5: [0.1, 0.2] }),
    },
  });
  const v = view([viewModel({ id: TEST })]);
  const e = forecastEstimate(
    { ...m, startingCurve: startCurve() },
    v,
    now,
    false,
    p,
  );
  assert.equal(e.pay.source, 'curve');
  assert.equal(e.pay.exact, true);
  assert.equal(badgeText(e.pay), 'Starting estimate');
  assert.equal(
    estimateLabel(e.pay),
    'Starting estimate from Macs like yours, not this Mac’s forecast',
  );
  assert.match(
    networkPayLine(e.pay, money),
    /^Macs like yours at this load: \$0\.\d+–\$0\.\d+\/hr$/,
  );
  assert.match(
    networkPayDetail(e.pay, 'Test', money, num),
    /^BloomGauge’s starting estimate for Test at this load: .* per warm hour, from Macs like yours in Darkbloom’s public numbers, about 40 Macs at a time\. It is not from this Mac’s own work on Test\.$/,
  );
  // This class's own bins still come first.
  const own = poll({
    [TEST]: { 'M5 Pro|48': binned(0.1, 0.2, { 5: [0.13, 0.25] }) },
  });
  assert.equal(
    forecastEstimate({ ...m, startingCurve: startCurve() }, v, now, false, own)
      .pay.source,
    'poll-bin',
  );
  // Without a curve the chain is as before: the similar class's bins.
  assert.equal(forecastEstimate(m, v, now, false, p).pay.who, 'similar');
});

test('enough own history: the Mac’s own forecast stays, and no starting estimate is shown', () => {
  const m = outlookModel({
    startingCurve: startCurve(),
    forecast: forecast({
      state: 'estimate',
      usd: 0.05,
      usdPerHour: 0.05,
      basis: 'completed_hour_history',
      reasonCodes: [],
      support: { completedHours: 12, distinctDates: 4 },
    }),
  });
  assert.equal(forecastReading(m, now).rate, 0.05);
  assert.equal(
    forecastEstimate(m, view([viewModel()]), now, false, empty),
    null,
  );
});

test('an all-hardware starting curve is never shown: where nothing else applies, no public pay data', () => {
  // Strategy Lab, Oct 3: fitted mostly on Max and Ultra Macs, it misleads exactly the unusual or
  // small Macs that would reach it (~2.5x a base M4 32 GB's real gemma pay).
  const m = outlookModel({ model: TEST });
  const other = startCurve({ sameHardware: false });
  const none = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: other,
  });
  assert.equal(none.pay, null);
  assert.equal(none.noPay, 'none');
  assert.equal(NO_ESTIMATE, 'No public pay data for Macs like this yet');
  assert.equal(curvePay(other, { kind: 'now', pressure: 1, high: null }), null);
  // Not on the Demand tab's views either (no network figure for this model here); this Mac's
  // own older hours still come before nothing.
  const v0 = view([]);
  assert.equal(
    forecastEstimate({ ...m, startingCurve: other }, v0, now, false, empty)
      .noPay,
    'none',
  );
  assert.equal(
    historyEstimate({ ...m, startingCurve: other }, '2', v0, now, false, empty)
      .noPay,
    'none',
  );
  const v = view([viewModel({ id: TEST })]);
  const own = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: other,
    own: { usd: 0.02, hours: 7, asOf: null, complete: true },
  });
  assert.equal(own.pay.source, 'own-old');
  // The stand-in rule (a similar class, scaled) still comes earlier in the chain.
  const similar = poll({
    [TEST]: { 'M5 Max|64': binned(0.1, 0.2, { 5: [0.1, 0.2] }) },
  });
  assert.equal(
    forecastEstimate({ ...m, startingCurve: other }, v, now, false, similar).pay
      .who,
    'similar',
  );
});

test('a network-scale curve (any class) is a rough guide: after the like-for-like tiers, before the all-Macs poll', () => {
  const m = outlookModel({ model: TEST });
  const scale = startCurve({
    sameHardware: false,
    scale: 'network',
    thin: true,
  });
  assert.equal(readStartingCurve({ ...scale }).scale, 'network');
  assert.equal(readStartingCurve({ ...scale, scale: 'x' }).scale, undefined);
  const at = { kind: 'now', pressure: 1, high: null };
  const c = curvePay(scale, at);
  assert.equal(c.source, 'curve');
  assert.equal(c.scale, true);
  // With nothing else known it is the estimate, labelled rough (never "Starting estimate").
  const n = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: scale,
  }).pay;
  assert.equal(n.scale, true);
  assert.equal(badgeText(n), 'Rough estimate');
  assert.match(
    networkPayLine(n, money),
    /^All Macs on the network \(any class\), at this load: /,
  );
  // Next hour reads as a range from other Macs, like the rough poll tiers.
  assert.match(
    nextHourCell(null, { pay: n }, money, '').from,
    /other Macs \(rough\)/,
  );
  // A like-for-like tier comes first: a same-class poll row or a stand-in class.
  const similar = poll({
    [TEST]: { 'M5 Max|64': binned(0.1, 0.2, { 5: [0.1, 0.2] }) },
  });
  const v = view([viewModel({ id: TEST })]);
  assert.equal(
    forecastEstimate({ ...m, startingCurve: scale }, v, now, false, similar).pay
      .who,
    'similar',
  );
  // The all-Macs poll row comes after it.
  const all = poll({
    [TEST]: { 'all|all': binned(0.05, 0.4, { 5: [0.05, 0.4] }) },
  });
  const f = forecastEstimate(
    { ...m, startingCurve: scale },
    v,
    now,
    false,
    all,
  ).pay;
  assert.ok(f, 'an estimate exists');
});

test('a network-scale curve that rarely earns says so, not "no estimate"', () => {
  const scale = startCurve({
    sameHardware: false,
    scale: 'network',
    thin: true,
    paysRarely: true,
    level: 0,
    range: [0.25, 4],
  });
  const n = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: scale,
  }).pay;
  assert.equal(n.scale, true);
  assert.equal(n.rarely, true);
  assert.match(
    networkPayLine(n, money),
    /^All Macs on the network \(any class\), at this load: under /,
  );
  assert.match(nextHourCell(null, { pay: n }, money, '—').text, /^under /);
});

test("the Network table reads a model the outlook does not list from its starting curve, at the table's load", () => {
  const scale = {
    level: 0.08,
    exponent: 1,
    range: [0.5, 2],
    sameHardware: false,
    scale: 'network',
    thin: true,
    paysRarely: false,
    macs: 10,
    days: 1,
    pressureSpan: [0.07, 0.72],
  };
  const cap = {
    id: 'mimo',
    warm_providers: 12,
    active_requests: 12,
    queued_requests: 1,
  };
  const v = view([], { startingCurves: { mimo: scale } });
  const e = capacityEstimate(cap, v, now);
  assert.equal(e.pay.scale, true);
  assert.equal(e.demand.now, 13 / 12);
  // The curve is read at that load: level x (load + 0.01), wide.
  const mid = 0.08 * (13 / 12 + 0.01);
  assert.ok(e.pay.range[0] < mid && e.pay.range[1] > mid);
  const cell = nextHourCell(null, e, money, '—');
  assert.notEqual(cell.text, '—');
  assert.equal(cell.from, 'other Macs (rough)');
  // No curve for it, or no Mac taking its work: nothing, the cell stays "—".
  assert.equal(capacityEstimate({ ...cap, id: 'other' }, v, now), null);
  assert.equal(capacityEstimate({ ...cap, warm_providers: 0 }, v, now), null);
  assert.equal(capacityEstimate(cap, view([]), now), null);
});

test('a model that can\'t run here still shows the network figure, marked cantRun, only where asked', () => {
  const scale = { level: 0.08, exponent: 1, range: [0.5, 2], sameHardware: false, scale: 'network', thin: true, paysRarely: false, macs: 10, days: 1, pressureSpan: [0.07, 0.72] };
  const cap = { id: 'mimo', warm_providers: 12, active_requests: 12, queued_requests: 1 };
  const v = view([{ id: 'mimo', fits: false, why: 'size' }], { startingCurves: { mimo: scale } });
  // The table's rows: the figure, flagged.
  const e = capacityEstimate(cap, v, now);
  assert.equal(e.cantRun, true);
  assert.equal(e.pay.scale, true);
  assert.notEqual(nextHourCell(null, e, money, '—').text, '—');
  // Everywhere else the rule is as before: no figure, "Can't run".
  const plain = networkEstimate('mimo', scan, v, now, false, { curve: readStartingCurve(scale) });
  assert.equal(plain.noPay, 'no-fit');
  assert.equal(plain.pay, null);
  assert.equal(plain.cantRun, undefined);
  // A listed model with no forecast of its own: the same, only when asked.
  const m = outlookModel({ model: 'mimo', startingCurve: scale });
  assert.equal(forecastEstimate(m, v, now, false).noPay, 'no-fit');
  const shown = forecastEstimate(m, v, now, false, undefined, undefined, true);
  assert.equal(shown.cantRun, true);
  assert.ok(shown.pay);
  // A model that fits is never flagged.
  const fits = view([{ id: 'mimo', fits: true, why: null }], { startingCurves: { mimo: scale } });
  assert.equal(capacityEstimate(cap, fits, now).cantRun, undefined);
});

test('a starting curve from few Macs is wider, labelled, and after the network figures', () => {
  const m = outlookModel({ model: TEST });
  const s = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: startCurve(),
  }).pay;
  // Few Macs so far: not promoted ahead of other classes, wider again, and said.
  const p = poll({
    [TEST]: { 'M5 Max|64': binned(0.1, 0.2, { 5: [0.1, 0.2] }) },
  });
  const v = view([viewModel({ id: TEST })]);
  assert.equal(
    forecastEstimate(
      { ...m, startingCurve: { ...startCurve(), thin: true } },
      v,
      now,
      false,
      p,
    ).pay.who,
    'similar',
  );
  const t = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: startCurve({ thin: true }),
  }).pay;
  assert.ok(near(t.range[0], s.range[0] * 0.8));
  assert.ok(near(t.range[1], s.range[1] * 1.25));
  assert.equal(
    estimateLabel(t, { history: true }),
    'Starting estimate from Macs like yours (few Macs so far), not this Mac’s history',
  );
  assert.match(
    networkPayLine(t, money),
    /^Macs like yours at this load \(few Macs so far\): /,
  );
  assert.match(
    networkPayDetail(t, 'Test', money, num),
    /Few Macs so far, so the range is wide\./,
  );
});

test('the detail says how many Macs at a time and over how many days, when the file says', () => {
  const at = (over) =>
    networkPayDetail(
      networkEstimate(TEST, scan, null, now, false, {
        poll: empty,
        curve: startCurve(over),
      }).pay,
      'Test',
      money,
      num,
    );
  assert.match(
    at({ days: 3 }),
    / public numbers, about 40 Macs at a time over 3 days\./,
  );
  assert.match(
    at({ macs: 1, days: 1 }),
    / public numbers, about 1 Mac at a time over 1 day\./,
  );
  assert.match(
    at({ days: null }),
    / public numbers, about 40 Macs at a time\./,
  );
  assert.equal(
    readStartingCurve({ level: 0.1, exponent: 0.5, days: 3 }).days,
    3,
  );
  for (const bad of [0, -1, 2.5, '3'])
    assert.equal(
      readStartingCurve({ level: 0.1, exponent: 0.5, days: bad }).days,
      null,
    );
});

test('outside the demand a starting curve was measured at, its range widens and says so', () => {
  // Demand now 1.03; measured at 0.05-0.3: wider on both sides.
  const inside = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: startCurve({ span: [0.05, 1.5] }),
  }).pay;
  const outside = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: startCurve({ span: [0.05, 0.3] }),
  }).pay;
  assert.equal(inside.beyond, false);
  assert.equal(outside.beyond, true);
  const k = Math.exp(0.5 * (Math.log(1.04) - Math.log(0.31)));
  assert.ok(near(outside.range[0], inside.range[0] / k));
  assert.ok(near(outside.range[1], inside.range[1] * k));
  assert.match(
    networkPayDetail(outside, 'Test', money, num),
    /This demand level is outside what those Macs saw, so the range is wider\./,
  );
});

test('a starting curve whose range is all zeros still spans its estimate', () => {
  // v1 has curves whose middle half of windows paid nothing (range [0, 0]).
  const z = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: startCurve({ range: [0, 0] }),
  }).pay;
  const v = 0.08 * (1.03 + 0.01) ** 0.5;
  assert.equal(z.range[0], 0);
  assert.ok(near(z.range[1], v * 1.15 * 1.3));
});

test('a starting curve that rarely pays says so, with its average, never a range that leaves it out', () => {
  const c = readStartingCurve({
    level: 0.003,
    exponent: 0.5,
    range: [0, 1],
    sameHardware: true,
    paysRarely: true,
    macs: 1,
  });
  assert.equal(c.paysRarely, true);
  const e = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: c,
  });
  const v = 0.003 * (1.03 + 0.01) ** 0.5;
  assert.equal(e.pay.rarely, true);
  assert.ok(near(e.pay.usd, v));
  assert.ok(e.pay.range[0] <= e.pay.usd && e.pay.usd <= e.pay.range[1]);
  assert.equal(networkRateText(e, money), 'under $0.01');
  assert.equal(
    networkPayLine(e.pay, money),
    'Macs like yours at this load: rarely earns: most hours $0, under $0.01/hr on average',
  );
  assert.match(
    networkPayDetail(e.pay, 'Test', money, num),
    /^BloomGauge’s starting estimate for Test at this load: rarely earns: most hours \$0, under \$0\.01\/hr on average, from Macs like yours in Darkbloom’s public numbers, about 1 Mac at a time\./,
  );
  // A larger average reads as one.
  const big = networkEstimate(TEST, scan, null, now, false, {
    poll: empty,
    curve: { ...c, level: 0.2 },
  });
  assert.equal(networkRateText(big, money), `~${money(0.2 * 1.04 ** 0.5)}`);
});

test('an empty demand level between two with data is read between them, and says so', () => {
  // Qwen3.8 at 0.89 (Strategy Lab, Oct 3): 0.75–1 empty, 0.5–0.75 $0.128, 1–1.5 $0.190.
  const bin = (low, high, mean) => ({
    low,
    high,
    mean,
    median: mean,
    windows: 40,
    macs: 5,
    paid: 0.8,
  });
  const bins = EDGES.map(() => null);
  bins[3] = bin(0.1, 0.15, 0.128);
  bins[5] = bin(0.15, 0.23, 0.19);
  const p = poll({ [QWEN]: { 'M5 Pro|48': { ...row(0.1, 0.2), bins } } });
  const e = networkEstimate(
    QWEN,
    { ...scan, pressure: 0.89 },
    view([viewModel()]),
    now,
    false,
    { poll: p, table: NOROWS },
  );
  assert.equal(e.pay.source, 'poll-bin');
  assert.equal(e.pay.nearest, false);
  assert.ok(near(e.pay.usd, 0.128 + (0.19 - 0.128) * (0.14 / 0.25)));
  assert.ok(Math.abs(e.pay.usd - 0.16) < 0.005);
  assert.deepEqual(e.pay.range, [0.1, 0.23]);
  assert.equal(
    networkPayLine(e.pay, money),
    'Macs like yours with it loaded, at today’s demand (0.89 per warm Mac; between demand levels with data, 0.5–0.75 and 1–1.5): about $0.16/hr',
  );
  assert.match(
    networkPayDetail(e.pay, 'Qwen3.8', money, num),
    /There were too few readings at 0\.89, so this is read between the demand levels with data on either side \(0\.5–0\.75 and 1–1\.5\)\./,
  );
  // A band with no data of its own, between two that have some: read at its middle.
  const band = historyEstimate(
    outlookModel(),
    '3',
    view([viewModel()]),
    now,
    false,
    p,
    NOROWS,
  );
  assert.deepEqual(band.pay.at, { kind: 'band', pressure: 1, high: 2 });
  // 1–2 covers 1–1.5 (data): not between, its own bin.
  assert.equal(band.pay.between, undefined);
  // At the top edge there is no level above: the nearest, as before.
  const top = networkEstimate(
    QWEN,
    { ...scan, pressure: 1.7 },
    view([viewModel()]),
    now,
    false,
    { poll: p, table: NOROWS },
  );
  assert.equal(top.pay.nearest, true);
  assert.equal(top.pay.between, undefined);
});

test('a demand level where most windows earn $0 says "rarely earns", never a range that leaves out its average', () => {
  // Qwen3.5-9B (Strategy Lab, Oct 3): mean $0.0013/h, p25 $0, p75 $0.00034.
  const bins = EDGES.map(() => null);
  bins[5] = {
    low: 0,
    high: 0.00034,
    mean: 0.0013,
    median: 0,
    windows: 40,
    macs: 5,
    paid: 0.1,
  };
  const p = poll({ [QWEN]: { 'M5 Pro|48': { ...row(0, 0.001), bins } } });
  const e = networkEstimate(QWEN, scan, view([viewModel()]), now, false, {
    poll: p,
    table: NOROWS,
  });
  assert.equal(e.pay.source, 'poll-bin');
  assert.equal(e.pay.rarely, true);
  assert.equal(networkRateText(e, money), 'under $0.01');
  assert.equal(
    networkPayLine(e.pay, money),
    'Macs like yours with it loaded, at today’s demand (1.03 per warm Mac): rarely earns: most hours $0, under $0.01/hr on average',
  );
  assert.match(
    networkPayDetail(e.pay, 'Qwen3.5 9B', money, num),
    /made under \$0\.01 per hour each on average when .*; most 10-minute windows paid \$0\)\./,
  );
  // A larger average reads as one; p75 = 0 is rarely too.
  bins[5] = { ...bins[5], low: 0, high: 0, mean: 0.04 };
  const big = networkEstimate(QWEN, scan, view([viewModel()]), now, false, {
    poll: p,
    table: NOROWS,
  });
  assert.equal(big.pay.rarely, true);
  assert.equal(networkRateText(big, money), `~${money(0.04)}`);
  assert.match(
    networkPayLine(big.pay, money),
    /: rarely earns: most hours \$0, about \$0\.04\/hr on average$/,
  );
  // A bin whose p75 is above its mean is a range, as before.
  bins[5] = { ...bins[5], low: 0.02, high: 0.06, mean: 0.04 };
  const plain = networkEstimate(QWEN, scan, view([viewModel()]), now, false, {
    poll: p,
    table: NOROWS,
  });
  assert.equal(plain.pay.rarely, false);
  assert.match(networkPayLine(plain.pay, money), /: about \$0\.04\/hr$/);
});

test('Where the work is: a rough estimate reads as a range from other Macs, never one "≈" figure from Macs like yours', () => {
  const cents = (usd) => `${Math.round(usd * 100)}¢`;
  // Qwen 3.5 35B A3B on an M5 Pro 48 (Oct 23): no row for the class, the poll's all-Macs row has
  // bins either side of today's demand (0.54) and none at 0.5-0.75; it read "≈18¢/h".
  const m = outlookModel({
    model: QWEN35,
    networkDemand: { ...scan, pressure: 0.54 },
  });
  const p = poll({
    [QWEN35]: { all: binned(0.01, 0.06, { 2: [0.07, 0.13], 4: [0.2, 0.22] }) },
  });
  const e = forecastEstimate(
    m,
    view([viewModel({ id: QWEN35 })]),
    now,
    false,
    p,
    NOROWS,
  );
  assert.equal(e.pay.who, 'all');
  assert.equal(badgeText(e.pay), 'Rough estimate');
  const cell = nextHourCell(null, e, cents, '—');
  assert.equal(cell.short, '7–22¢/h');
  assert.equal(cell.text, '7¢–22¢');
  assert.equal(cell.from, 'other Macs (rough)');
  assert.ok(!cell.short.includes('≈'));
  // The same model with Macs like yours at this load: the figure and the old words.
  const like = forecastEstimate(
    m,
    view([viewModel({ id: QWEN35 })]),
    now,
    false,
    poll({ [QWEN35]: { 'M5 Pro|48': binned(0.01, 0.06, { 3: [0.1, 0.14] }) } }),
    NOROWS,
  );
  assert.equal(badgeText(like.pay), 'Network estimate');
  const clean = nextHourCell(null, like, cents, '—');
  assert.equal(clean.short, '≈12¢/h');
  assert.equal(clean.from, 'Macs like yours');
  // This Mac's own forecast wins and a starting curve keeps its look.
  assert.deepEqual(nextHourCell(0.065, null, cents, '—'), {
    text: '7¢',
    short: '≈7¢/h',
    from: 'your Mac',
  });
  assert.deepEqual(nextHourCell(null, null, cents, '—'), {
    text: '—',
    short: '—',
    from: '',
  });
  // 'under 1¢' stays a words figure.
  const tiny = forecastEstimate(
    m,
    view([viewModel({ id: QWEN35 })]),
    now,
    false,
    poll({ [QWEN35]: { all: binned(0, 0.001, { 3: [0, 0.0004] }) } }),
    NOROWS,
  );
  assert.equal(nextHourCell(null, tiny, cents, '—').short, 'under 1¢/h');
});
