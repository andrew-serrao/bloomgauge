import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  BIN_COUNT,
  EDGES,
  FILE_NOW_SECONDS,
  LIVE_NOW_SECONDS,
  MAX_COLUMNS,
  ROW_BINS,
  RULES,
  answerParts,
  bandName,
  bestOf,
  binOf,
  buildTable,
  candidateIds,
  cellLabel,
  cellOf,
  fillOf,
  rowLevel,
  chartPlan,
  chipName,
  columnNames,
  headText,
  detailText,
  explainText,
  hoursText,
  loadNow,
  ownDays,
  ownSpan,
  ownStart,
  PAY_EPOCH,
  WORTH_AXIS,
  WORTH_EDGES,
  LOAD_AXIS,
  ownAxis,
  ownLevels,
  ownRows,
  pickColumns,
  defaultBasis,
  hasOwnCurve,
  FIT,
  fitAt,
  fitCurve,
  fitPoints,
  loadAtPosition,
  readAt,
  publicRows,
  shownRows,
  tokenPriced,
  tokenRows,
  drops,
  readOwnReport,
  shown,
  sourceText,
  payText,
  usualLoad,
  usualText,
  weightOf,
  yTicks,
} = await import('./analysis-compare.ts');
const { PAY_ZONE_BIN_EDGES } = await import('./pay-zone-table.ts');
const { readLiveZones, MIN_BIN_WINDOWS } = await import('./pay-zones.ts');

// -- The approved mock's real public numbers: an M5 Pro with 48 GB, built Oct 14 22:00 UTC ------
// (data-1.61/mock/mock-real-data.json: windows w, mean $/h v, per load bin; hourly = the last 168
// hours of load; now = load at the file's build).
const GEMMA = 'gemma-4-26b-qat-4bit';
const GPT = 'gpt-oss-20b';
const QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';
const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const bins = (w, v) => w.map((n, i) => [n, v[i]]);
const N = null;
const REAL = {
  [GEMMA]: {
    exact: bins(
      [20, 374, 462, 90, 22, 9, 5, 3],
      [0.00366, 0.0211, 0.0722, 0.0879, 0.0726, 0.09, 0.0752, 0.0746],
    ),
    chip: bins(
      [20, 374, 462, 90, 22, 9, 5, 3],
      [0.00503, 0.0284, 0.0786, 0.0914, 0.0775, 0.0878, 0.0725, 0.072],
    ),
    now: 0.489,
  },
  [GPT]: {
    chip: bins(
      [0, 0, 7, 14, 7, 60, 333, 103],
      [N, N, 0.0155, 0.0186, 0.0208, 0.0127, 0.0143, 0.0162],
    ),
    now: 3.05,
  },
  [QWEN36]: {
    exact: bins(
      [483, 301, 57, 0, 0, 0, 0, 0],
      [0.00261, 0.0114, 0.0666, N, N, N, N, N],
    ),
    chip: bins(
      [590, 338, 57, 0, 0, 0, 0, 0],
      [0.00431, 0.0205, 0.0894, N, N, N, N, N],
    ),
    now: 0.053,
  },
  [QWEN38]: {
    exact: bins(
      [229, 101, 59, 14, 2, 0, 0, 0],
      [0.0036, 0.00741, 0.0306, 0.102, 0.0547, N, N, N],
    ),
    chip: bins(
      [502, 309, 126, 20, 4, 0, 0, 0],
      [0.00353, 0.0104, 0.0555, 0.0946, 0.0886, N, N, N],
    ),
    now: 0.398,
  },
};
const GEMMA_HOURLY = [
  0.299, 0.313, 0.386, 0.152, 0.179, 0.353, 0.444, 0.486, 0.305, 0.33, 0.313,
  0.361, 0.229, 0.259, 0.241, 0.324, 0.321, 0.295, 0.364, 0.248, 0.34, 0.276,
  0.617, 0.324, 0.342, 0.528, 0.166, 0.41, 0.244, 0.433, 0.23, 0.165, 0.096,
  0.149, 0.315, 0.404, 0.238, 0.28, 0.184, 0.309, 0.528, 0.494, 0.303, 0.475,
  0.139, 0.277, 0.369, 0.343, 0.289, 0.129, 0.201, 0.255, 0.238, 0.355, 0.393,
  0.407, 0.405, 0.15, 0.168, 0.103, 0.154, 0.154, 0.119, 0.223, 0.325, 0.259,
  0.628, 0.493, 0.352, 0.179, 0.349, 0.173, 0.096, 0.097, 0.177, 0.107, 0.106,
  0.069, 0.235, 0.163, 0.156, 0.123, 0.266, 0.101, 0.137, 0.132, 0.257, 0.242,
  0.581, 0.355, 0.298, 0.264, 0.207, 0.1, 0.117, 0.111, 0.112, 0.105, 0.168,
  0.108, 0.848, 0.775, 0.307, 0.159, 0.447, 0.165, 0.286, 0.195, 0.397, 0.223,
  0.464, 0.623, 1.72, 1.3, 0.826, 0.735, 0.825, 0.863, 0.395, 0.157, 0.279,
  0.298, 0.152, 0.114, 0.25, 0.314, 0.375, 0.147, 0.391, 0.208, 0.322, 0.209,
  0.29, 0.204, 0.384, 0.374, 0.594, 0.427, 0.436, 0.334, 0.421, 0.439, 0.253,
  0.233, 0.566, 0.484, 0.437, 0.232, 0.255, 0.375, 0.425, 0.296, 0.181, 0.169,
  0.288, 0.21, 0.241, 0.171, 0.32, 0.507, 0.334, 0.463, 0.327, 0.238, 0.232,
  0.176, 0.191, 0.314,
];
const QWEN36_HOURLY = [
  0.124, 0.13, 0.088, 0.102, 0.129, 0.115, 0.066, 0.107, 0.184, 0.21, 0.272,
  0.069, 0.077, 0.065, 0.051, 0.072, 0.102, 0.085, 0.124, 0.112, 0.125, 0.096,
  0.196, 0.108, 0.194, 0.112, 0.147, 0.143, 0.131, 0.111, 0.109, 0.08, 0.128,
  0.118, 0.122, 0.188, 0.12, 0.142, 0.096, 0.139, 0.13, 0.117, 0.178, 0.134,
  0.098, 0.108, 0.07, 0.032, 0.047, 0.107, 0.055, 0.064, 0.104, 0.037, 0.051,
  0.068, 0.077, 0.089, 0.104, 0.061, 0.079, 0.338, 0.278, 0.234, 0.071, 0.061,
  0.193, 0.414, 0.395, 0.239, 0.202, 0.191, 0.277, 0.085, 0.068, 0.056, 0.078,
  0.09, 0.07, 0.116, 0.086, 0.086, 0.105, 0.076, 0.074, 0.034, 0.09, 0.136,
  0.323, 0.258, 0.165, 0.088, 0.071, 0.074, 0.078, 0.047, 0.06, 0.187, 0.179,
  0.238, 0.051, 0.055, 0.04, 0.176, 0.112, 0.14, 0.073, 0.056, 0.076, 0.123,
  0.101, 0.09, 0.025, 0.036, 0.019, 0.183, 0.206, 0.155, 0.043, 0.046, 0.027,
  0.078, 0.068, 0.059, 0.079, 0.048, 0.037, 0.02, 0.02, 0.023, 0.053, 0.075,
  0.105, 0.043, 0.058, 0.033, 0.096, 0.136, 0.069, 0.027, 0.026, 0.021, 0.134,
  0.126, 0.222, 0.046, 0.048, 0.022, 0.2, 0.131, 0.137, 0.053, 0.048, 0.061,
  0.117, 0.122, 0.065, 0.035, 0.031, 0.028, 0.051, 0.041, 0.062, 0.025, 0.043,
  0.01, 0.034, 0.061,
];
const FIRST_HOUR = Date.UTC(2026, 9, 7, 22) / 1000;
const BUILT = Date.UTC(2026, 9, 14, 22, 0, 51) / 1000;
const CELL = 'M5 Pro|48';

const zonesOf = (rows = REAL) => ({
  generatedAt: BUILT,
  classes: {
    [CELL]: {
      typical: null,
      typicalWindows: 0,
      models: Object.fromEntries(
        Object.entries(rows).flatMap(([id, r]) =>
          r.exact ? [[id, r.exact]] : [],
        ),
      ),
      methods: Object.fromEntries(
        Object.entries(rows).flatMap(([id, r]) =>
          r.exact ? [[id, 'loaded']] : [],
        ),
      ),
    },
  },
  chip: {
    cell: 'M5 Pro|all',
    models: Object.fromEntries(
      Object.entries(rows).map(([id, r]) => [id, r.chip]),
    ),
    methods: Object.fromEntries(Object.keys(rows).map((id) => [id, 'loaded'])),
  },
});
const model = (id, over = {}) => ({
  id,
  fits: true,
  pressureNow: REAL[id].now,
  pressureNowAt: BUILT,
  pressureNowSource: 'file',
  pressure: id === GEMMA ? GEMMA_HOURLY : id === QWEN36 ? QWEN36_HOURLY : [],
  ...over,
});
const viewOf = (over = {}) => ({
  status: 'ok',
  start: FIRST_HOUR,
  models: [GEMMA, GPT, QWEN36, QWEN38].map((id) => model(id)),
  ...over,
});
const IDS = [GEMMA, GPT, QWEN36, QWEN38];
const mock = (over = {}) =>
  buildTable({
    ids: IDS,
    rows: publicRows(zonesOf(), CELL),
    basis: 'pool',
    view: viewOf(),
    now: BUILT + 60,
    ...over,
  });
const winners = (cells) => cells.filter((c) => c.best).map((c) => c.model);

test('the load bins are the Model demand bar\'s, the table skips "under 0.1"', () => {
  assert.deepEqual([...EDGES], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2]);
  assert.deepEqual([...EDGES], PAY_ZONE_BIN_EDGES);
  assert.equal(BIN_COUNT, 8);
  assert.deepEqual([...ROW_BINS], [1, 2, 3, 4, 5, 6, 7]);
  assert.deepEqual(
    [0, 0.0999, 0.1, 0.2499, 0.25, 0.74, 0.75, 1, 1.49, 1.5, 2, 3.05, 40].map(
      (x) => binOf(x),
    ),
    [0, 0, 1, 1, 2, 3, 4, 5, 5, 6, 7, 7, 7],
  );
  assert.deepEqual(
    [0, 1, 2, 3, 4, 5, 6, 7].map((b) => bandName(b)),
    [
      'under 0.1',
      '0.1 to 0.25',
      '0.25 to 0.5',
      '0.5 to 0.75',
      '0.75 to 1',
      '1 to 1.5',
      '1.5 to 2',
      '2 or more',
    ],
  );
});

test("the thresholds are named placeholders in one place, and the public one is the tile's", () => {
  assert.deepEqual(
    { ...RULES },
    {
      showReadings: 12,
      winReadings: 30,
      showHalfHours: 4,
      winHalfHours: 10,
      tie: 0,
      minFirm: 2,
      usualMinHours: 24,
    },
  );
  assert.equal(RULES.showReadings, MIN_BIN_WINDOWS);
});

test('a public number shows from 12 readings and wins a row from 30', () => {
  const row = (n, usd = 0.05, borrowed = false) => ({
    bins: bins([n, ...Array(7).fill(0)], [usd, N, N, N, N, N, N, N]),
    borrowed,
  });
  const kinds = [0, 1, 11, 12, 29, 30, 500].map(
    (n) => cellOf(row(n), 0, 'pool').kind,
  );
  assert.deepEqual(kinds, [
    'none',
    'few',
    'few',
    'rough',
    'rough',
    'firm',
    'firm',
  ]);
  // No figure behind the readings: a dash, never $0.
  assert.deepEqual(cellOf(row(40, N), 0, 'pool'), {
    kind: 'few',
    usd: null,
    count: 40,
    borrowed: false,
    absent: false,
  });
  assert.equal(shown(cellOf(row(40, N), 0, 'pool')), false);
  assert.equal(cellOf(row(40, -1), 0, 'pool').usd, null);
  assert.equal(cellOf(row(40, NaN), 0, 'pool').usd, null);
  // The same chip's any-memory numbers are never firm, however many readings.
  assert.equal(cellOf(row(500, 0.05, true), 0, 'pool').kind, 'rough');
  assert.equal(cellOf(row(500, 0.05, true), 0, 'pool').borrowed, true);
  // A model with no row at all.
  assert.deepEqual(cellOf(undefined, 3, 'pool'), {
    kind: 'none',
    usd: null,
    count: 0,
    borrowed: false,
    absent: true,
  });
});

test('Your Mac shows a number from 4 half-hours and wins a row from 10', () => {
  const row = (n) => ({
    bins: bins([n, ...Array(7).fill(0)], [0.1, N, N, N, N, N, N, N]),
    borrowed: false,
  });
  assert.deepEqual(
    [0, 1, 3, 4, 9, 10, 99].map((n) => cellOf(row(n), 0, 'own').kind),
    ['none', 'few', 'few', 'rough', 'rough', 'firm', 'firm'],
  );
});

test('best: firm numbers only, two to compare, the top one only (an exact tie names both)', () => {
  const firm = (usd) => ({
    kind: 'firm',
    usd,
    count: 99,
    borrowed: false,
    absent: false,
  });
  const rough = (usd) => ({
    kind: 'rough',
    usd,
    count: 14,
    borrowed: false,
    absent: false,
  });
  const dash = {
    kind: 'none',
    usd: null,
    count: 0,
    borrowed: false,
    absent: false,
  };
  assert.deepEqual(bestOf([firm(0.1), firm(0.05), dash, rough(0.2)]), [0]);
  // One green box per row (Andrew, Oct 20): 6.1¢ beats 5.1¢, so only 6.1¢ is best.
  assert.deepEqual(bestOf([firm(0.1), firm(0.08), firm(0.05)]), [0]);
  assert.deepEqual(bestOf([firm(0.051), firm(0.061)]), [1]);
  assert.deepEqual(bestOf([firm(0.1), firm(0.0999)]), [0]);
  assert.deepEqual(bestOf([firm(0.1), firm(0.1)]), [0, 1]);
  // One firm number, or a rough number above it, names nobody.
  assert.deepEqual(bestOf([firm(0.1), rough(0.3), dash]), []);
  assert.deepEqual(bestOf([rough(0.3), rough(0.2)]), []);
  assert.deepEqual(bestOf([null, firm(0.1), null]), []);
  assert.deepEqual(bestOf([]), []);
  // Nobody pays most when the top pays nothing.
  assert.deepEqual(bestOf([firm(0), firm(0)]), []);
});

test("rows: a model's own class row, else the same chip's, never bins of both, never legacy", () => {
  const rows = publicRows(zonesOf(), CELL);
  assert.deepEqual(
    [...rows.keys()].sort(),
    [GEMMA, GPT, QWEN36, QWEN38].sort(),
  );
  assert.equal(rows.get(GEMMA).borrowed, false);
  assert.deepEqual(rows.get(GEMMA).bins, REAL[GEMMA].exact);
  assert.equal(rows.get(GPT).borrowed, true);
  assert.deepEqual(rows.get(GPT).bins, REAL[GPT].chip);
  // A 'legacy' class row is not used: the model falls to the chip's row.
  const legacy = zonesOf();
  legacy.classes[CELL].methods[GEMMA] = 'legacy';
  assert.deepEqual(publicRows(legacy, CELL).get(GEMMA), {
    bins: REAL[GEMMA].chip,
    borrowed: true,
  });
  // ...and with no chip row either, it is not offered at all.
  delete legacy.chip.models[GEMMA];
  assert.equal(publicRows(legacy, CELL).has(GEMMA), false);
  legacy.chip.methods[GPT] = 'legacy';
  assert.equal(publicRows(legacy, CELL).has(GPT), false);
  // No zones, no class: nothing; a class the file lacks leaves the chip rows.
  assert.equal(publicRows(null, CELL).size, 0);
  assert.equal(publicRows(undefined, null).size, 0);
  assert.deepEqual(
    [...publicRows(zonesOf(), 'M5 Pro|24').keys()].sort(),
    [GEMMA, GPT, QWEN36, QWEN38].sort(),
  );
  assert.equal(chipName(zonesOf()), 'M5 Pro');
  assert.equal(chipName(null), null);
});

test('Macs like yours shows cents only from the site’s token-priced rows, by demand per Mac', () => {
  // Today's file prices every request at the network's prompt size: not shown.
  assert.equal(tokenPriced(readLiveZones(zonesOf())), false);
  assert.equal(tokenPriced(null), false);
  assert.equal(tokenRows(readLiveZones(zonesOf()), CELL).size, 0);
  const bins = (...usd) => usd.map((u) => (u === null ? [0, null] : [40, u]));
  const tokens = {
    edges: [0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16],
    classes: {
      [CELL]: { [GEMMA]: bins(null, null, null, 0.06, 0.12, null, null, null) },
      'M5 Pro|24': { [GPT]: bins(0.5, null, null, null, null, null, null, null) },
      'not a class': { [GEMMA]: bins(1, 1, 1, 1, 1, 1, 1, 1) },
    },
    chip: { [GEMMA]: bins(1, 1, 1, 1, 1, 1, 1, 1), [QWEN38]: bins(null, 0.02, null, null, null, null, null, null) },
  };
  const live = readLiveZones({ ...zonesOf(), tokens });
  assert.equal(tokenPriced(live), true);
  const rows = tokenRows(live, CELL);
  // The class's own row first; the chip's only for a model the class lacks, starred.
  assert.deepEqual([...rows.keys()].sort(), [GEMMA, QWEN38].sort());
  assert.deepEqual(rows.get(GEMMA), { bins: tokens.classes[CELL][GEMMA], borrowed: false });
  assert.equal(rows.get(QWEN38).borrowed, true);
  // Edges that are not one per bin, or no row at all: none.
  assert.equal(tokenPriced(readLiveZones({ ...zonesOf(), tokens: { ...tokens, edges: [0, 1] } })), false);
  assert.equal(tokenPriced(readLiveZones({ ...zonesOf(), tokens: { edges: tokens.edges, classes: {} } })), false);
  // The words say demand.
  assert.match(explainText('pool', WORTH_AXIS), /by model and demand/);
  // With blank levels, Right now and Usual never place a request load on the demand axis.
  const view = {
    status: 'ok',
    start: 0,
    models: [{ id: GEMMA, pressure: [3], active: 3, queued: 0, warm: 1, at: 100 }],
  };
  const table = buildTable({
    ids: [GEMMA],
    rows,
    basis: 'pool',
    view,
    now: 100,
    axis: WORTH_AXIS,
    levels: { now: () => null, usual: () => null },
  });
  assert.equal(table.now[0].load, null);
  assert.equal(table.now[0].cell, null);
  assert.equal(table.usual[0].usual, null);
});

test('the zones the app reads give the same rows (readLiveZones)', () => {
  const live = readLiveZones(zonesOf());
  assert.deepEqual(
    [...publicRows(live, CELL).keys()].sort(),
    IDS.slice().sort(),
  );
});

test("mock check, M5 Pro 48 GB: Gemma and Qwen 3.6 columns are the mock's numbers", () => {
  const t = mock();
  const col = (id) =>
    t.rows.map((r) => r.cells.find((c) => c.model === id).cell);
  const num = (cells) => cells.map((c) => (shown(c) ? c.usd : null));
  // 0.75 to 1 (22 readings, 7.3¢) pays less than 0.5 to 0.75 (90 readings, 8.8¢): shown as
  // measured, and marked (drops).
  assert.deepEqual(num(col(GEMMA)), [
    0.0211,
    0.0722,
    0.0879,
    0.0726,
    null,
    null,
    null,
  ]);
  assert.deepEqual(
    col(GEMMA).map((c) => c.kind),
    ['firm', 'firm', 'firm', 'rough', 'few', 'few', 'few'],
  );
  assert.deepEqual(num(col(QWEN36)), [
    0.0114,
    0.0666,
    null,
    null,
    null,
    null,
    null,
  ]);
  assert.deepEqual(
    col(QWEN36).map((c) => c.kind),
    ['firm', 'firm', 'none', 'none', 'none', 'none', 'none'],
  );
  // Qwen 3.8: 14 readings at 0.5 to 0.75 is a rough 10¢, not a winner.
  assert.deepEqual(num(col(QWEN38)), [
    0.00741,
    0.0306,
    0.102,
    null,
    null,
    null,
    null,
  ]);
  assert.equal(col(QWEN38)[2].kind, 'rough');
  assert.equal(col(QWEN38)[2].count, 14);
  // GPT-OSS has no 48 GB row: the all-M5-Pro row, gray, from 12 readings.
  assert.deepEqual(num(col(GPT)), [
    null,
    null,
    0.0186,
    null,
    0.0127,
    0.0143,
    0.0162,
  ]);
  assert.deepEqual(
    col(GEMMA).map((c) => !!c.drop),
    [false, false, false, true, false, false, false],
  );
  assert.deepEqual(
    col(GPT).map((c) => c.kind),
    ['none', 'few', 'rough', 'few', 'rough', 'rough', 'rough'],
  );
  assert.ok(col(GPT).every((c) => c.borrowed));
  assert.deepEqual([...t.borrowed], [GPT]);
});

test('mock check: Gemma pays most at 0.1 to 0.25 and at 0.25 to 0.5 (over Qwen 3.6), nobody is best at 0.5 to 0.75', () => {
  const t = mock();
  const by = (bin) => t.rows.find((r) => r.bin === bin).cells;
  assert.deepEqual(winners(by(1)), [GEMMA]);
  assert.deepEqual(winners(by(2)), [GEMMA]);
  assert.deepEqual(winners(by(3)), []);
  // Above 1 only GPT-OSS has numbers, in gray, and gray is never best.
  for (const bin of [4, 5, 6, 7]) assert.deepEqual(winners(by(bin)), []);
  assert.equal(t.anyBest, true);
  assert.equal(t.anyRough, true);
});

test('mock check: right now reads each model at its own load', () => {
  const t = mock();
  assert.deepEqual(
    t.now.map((c) => c.load),
    [0.489, 3.05, 0.053, 0.398],
  );
  // Gemma at 0.489 is in 0.25 to 0.5 (462 readings), GPT-OSS at 3.05 in "2 or more" (103, gray),
  // Qwen 3.6 at 0.053 under 0.1 (483), Qwen 3.8 at 0.398 in 0.25 to 0.5 (59).
  assert.deepEqual(
    t.now.map((c) => c.cell.usd),
    [0.0722, 0.0162, 0.00261, 0.0306],
  );
  assert.deepEqual(
    t.now.map((c) => c.cell.kind),
    ['firm', 'rough', 'firm', 'firm'],
  );
  assert.deepEqual(winners(t.now), [GEMMA]);
  assert.deepEqual(t.answer, { winners: [GEMMA], usd: 0.0722 });
  assert.deepEqual(
    answerParts(t.answer, (id) => ({ [GEMMA]: 'Gemma 4' })[id], 'pool'),
    [
      { text: 'Right now, ' },
      { text: 'Gemma 4', strong: true },
      { text: ' pays most: about 7.2¢ per hour serving.' },
    ],
  );
});

test('the sentence on top: a tie names both, a thin comparison says nothing', () => {
  const name = (id) => ({ a: 'Alpha', b: 'Beta', c: 'Gamma' })[id];
  const text = (answer, basis = 'pool') =>
    answerParts(answer, name, basis)
      ?.map((p) => p.text)
      .join('');
  assert.equal(
    text({ winners: ['a', 'b'], usd: 0.0666 }),
    'Right now, Alpha and Beta pay about the same: about 6.7¢ per hour serving.',
  );
  assert.equal(
    text({ winners: ['a', 'b', 'c'], usd: 0.05 }),
    'Right now, Alpha, Beta and Gamma pay about the same: about 5.0¢ per hour serving.',
  );
  assert.equal(
    text({ winners: ['a'], usd: 0.1 }, 'own'),
    'Right now, Alpha pays most on your Mac: about 10¢ per hour serving.',
  );
  assert.equal(answerParts(null, name, 'pool'), null);
  // Only one model has a firm number right now: no sentence.
  const thin = mock({
    view: viewOf({
      models: viewOf().models.filter((m) => m.id !== QWEN36 && m.id !== QWEN38),
    }),
    ids: [GEMMA, GPT],
  });
  assert.equal(thin.answer, null);
});

test("right now is a live reading for 5 minutes, the file's for 3 hours, else not known", () => {
  const base = {
    fits: true,
    pressureNow: 0.4,
    pressureNowAt: 1000,
    pressureNowSource: 'live',
  };
  assert.equal(loadNow(base, 1000 + LIVE_NOW_SECONDS - 1), 0.4);
  assert.equal(loadNow(base, 1000 + LIVE_NOW_SECONDS), null);
  assert.equal(
    loadNow({ ...base, pressureNowSource: 'file' }, 1000 + 7200),
    0.4,
  );
  assert.equal(
    loadNow({ ...base, pressureNowSource: 'file' }, 1000 + FILE_NOW_SECONDS),
    null,
  );
  // A phone's clock a few seconds behind the Mac's is fine; minutes behind is not.
  assert.equal(loadNow(base, 1000 - 30), 0.4);
  assert.equal(loadNow(base, 1000 - 120), null);
  assert.equal(loadNow({ ...base, pressureNow: 0 }, 1000), 0);
  for (const bad of [null, undefined, NaN, -1, Infinity, '0.4'])
    assert.equal(loadNow({ ...base, pressureNow: bad }, 1000), null);
  assert.equal(loadNow({ ...base, pressureNowAt: null }, 1000), null);
  assert.equal(loadNow({ ...base, fits: false }, 1000), null);
  assert.equal(loadNow(undefined, 1000), null);
});

test('an unknown load right now is a dash with its reason, never a number', () => {
  const stale = viewOf({
    models: viewOf().models.map((m) =>
      m.id === QWEN38 ? { ...m, pressureNow: null } : m,
    ),
  });
  const t = mock({ view: stale });
  const cell = t.now.find((c) => c.model === QWEN38);
  assert.equal(cell.cell, null);
  assert.equal(cell.load, null);
  assert.equal(
    detailText({ basis: 'pool', name: 'Qwen 3.8', cell }),
    'Qwen 3.8: load right now is not known.',
  );
  assert.equal(cellLabel('Qwen 3.8', cell), 'Qwen 3.8, right now: no number');
  // No network view at all: the whole row is dashes, the bands still work.
  const none = mock({ view: null });
  assert.ok(none.now.every((c) => c.cell === null));
  assert.ok(none.usual.every((c) => c.usual === null));
  assert.equal(none.answer, null);
  assert.deepEqual(winners(none.rows.find((r) => r.bin === 1).cells), [GEMMA]);
  // A view that is waiting or has no class is no view.
  assert.ok(
    mock({ view: viewOf({ status: 'waiting' }) }).now.every(
      (c) => c.cell === null,
    ),
  );
});

test("usual load: the 5th to 95th percentile of the last 168 complete hours (the mock's)", () => {
  assert.equal(GEMMA_HOURLY.length, 168);
  const g = usualLoad(FIRST_HOUR, GEMMA_HOURLY, BUILT);
  assert.deepEqual([g.lo, g.hi, g.hours], [0.106, 0.623, 168]);
  assert.equal(usualText(g), '0.1–0.6');
  const q = usualLoad(FIRST_HOUR, QWEN36_HOURLY, BUILT);
  assert.deepEqual([q.lo, q.hi], [0.025, 0.238]);
  assert.equal(usualText(q), '0.03–0.2');
  const t = mock();
  assert.deepEqual(
    t.usual.map((c) => c.usual && usualText(c.usual)),
    ['0.1–0.6', null, '0.03–0.2', null],
  );
  // A few minutes later it is the same week (the current, partial hour is left out).
  assert.deepEqual(usualLoad(FIRST_HOUR, GEMMA_HOURLY, BUILT + 1800), g);
  // An hour on, the oldest hour drops out.
  assert.equal(usualLoad(FIRST_HOUR, GEMMA_HOURLY, BUILT + 3600).hours, 167);
});

test('usual load needs a day of readings and ignores bad hours', () => {
  const day = Array.from({ length: 24 }, (_, i) => 0.1 * (i + 1));
  assert.deepEqual(
    usualLoad(FIRST_HOUR, day, FIRST_HOUR + 24 * 3600).hours,
    24,
  );
  assert.equal(
    usualLoad(FIRST_HOUR, day.slice(1), FIRST_HOUR + 24 * 3600),
    null,
  );
  const holes = [...day, null, NaN, -1, undefined, '1'];
  assert.equal(
    usualLoad(FIRST_HOUR, holes, FIRST_HOUR + holes.length * 3600).hours,
    24,
  );
  assert.equal(usualLoad(FIRST_HOUR, undefined, BUILT), null);
  assert.equal(usualText({ lo: 0.2, hi: 0.2, hours: 30 }), '0.2');
  assert.equal(usualText({ lo: 0.0312, hi: 2.17, hours: 30 }), '0.03–2.2');
});

test("Your Mac: the same table from this Mac's half-hours, and its words say so", () => {
  const report = readOwnReport({
    at: BUILT,
    from: BUILT - 30 * 86400,
    to: BUILT,
    edges: [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2],
    models: {
      [GEMMA]: {
        bins: [
          [2, 0.004],
          [36, 0.0236],
          [58, 0.0809],
          [13, 0.0985],
          [4, 0.0813],
          [1, 0.1],
          [0, null],
          [0, null],
        ],
      },
      [QWEN36]: {
        bins: [
          [9, 0.0023],
          [20, 0.0103],
          [5, 0.06],
          [0, null],
          [0, null],
          [0, null],
          [0, null],
          [0, null],
        ],
      },
    },
  });
  assert.equal(ownDays(report), 30);
  const t = buildTable({
    ids: IDS,
    rows: ownRows(report),
    basis: 'own',
    view: viewOf(),
    now: BUILT + 60,
  });
  const col = (id) =>
    t.rows.map((r) => r.cells.find((c) => c.model === id).cell.kind);
  assert.deepEqual(col(GEMMA), [
    'firm',
    'firm',
    'firm',
    'rough',
    'few',
    'none',
    'none',
  ]);
  assert.deepEqual(col(QWEN36), [
    'firm',
    'rough',
    'none',
    'none',
    'none',
    'none',
    'none',
  ]);
  assert.deepEqual(col(GPT), Array(7).fill('none'));
  assert.ok(t.grid[IDS.indexOf(GPT)].every((c) => c.absent));
  assert.equal(t.borrowed.size, 0);
  // Gemma and Qwen 3.6 are both firm at 0.1 to 0.25: Gemma is 2x, the only winner.
  assert.deepEqual(winners(t.rows.find((r) => r.bin === 1).cells), [GEMMA]);
  const cell = (id, row) =>
    (row === 'now' ? t.now : t.rows.find((r) => r.bin === row).cells).find(
      (c) => c.model === id,
    );
  const text = (id, row) =>
    detailText({
      basis: 'own',
      name: { [GEMMA]: 'Gemma 4', [GPT]: 'GPT-OSS', [QWEN36]: 'Qwen 3.6' }[id],
      cell: cell(id, row),
      days: 30,
    });
  assert.equal(
    text(GEMMA, 1),
    'Gemma 4 at load 0.1 to 0.25: about 2.4¢ per hour serving. 18 hours on your Mac. Best at this load.',
  );
  assert.equal(
    text(GEMMA, 2),
    'Gemma 4 at load 0.25 to 0.5: about 8.1¢ per hour serving. 29 hours on your Mac.',
  );
  assert.equal(
    text(QWEN36, 2),
    'Qwen 3.6 at load 0.25 to 0.5: about 6.0¢ per hour serving. A rough guess: only 2.5 hours on your Mac, 5 hours needed to count as best.',
  );
  assert.equal(
    text(GEMMA, 4),
    'Gemma 4 at load 0.75 to 1: about 8.1¢ per hour serving. A rough guess: only 2 hours on your Mac, 5 hours needed to count as best. Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.',
  );
  assert.equal(
    text(GEMMA, 5),
    'Gemma 4 at load 1 to 1.5: no number yet. Only 30 minutes on your Mac, 2 hours needed.',
  );
  assert.equal(
    text(GEMMA, 6),
    'Gemma 4 at load 1.5 to 2: no data. Your Mac has not run it at this load.',
  );
  assert.equal(
    text(GPT, 3),
    'GPT-OSS: no data. Your Mac has not run this model in the last 30 days.',
  );
  assert.equal(
    explainText('own'),
    'Pay per hour serving this Mac earned with each model, at each load. Load is requests per Mac serving it.',
  );
  assert.equal(
    sourceText('own', 30),
    'Paid credits on this Mac, last 30 days.',
  );
  // No day count: the hosted file's look-back is the site's to change (7 days, moving to 31).
  assert.equal(sourceText('pool'), 'Public list-price estimates, not pay.');
});

test('the line under a tapped number gives its reason (Macs like yours)', () => {
  const t = mock();
  const name = {
    [GEMMA]: 'Gemma 4',
    [GPT]: 'GPT-OSS',
    [QWEN36]: 'Qwen 3.6',
    [QWEN38]: 'Qwen 3.8',
  };
  const cell = (id, row) =>
    (row === 'now'
      ? t.now
      : row === 'usual'
        ? t.usual
        : t.rows.find((r) => r.bin === row).cells
    ).find((c) => c.model === id);
  const text = (id, row) =>
    detailText({
      basis: 'pool',
      name: name[id],
      cell: cell(id, row),
      chip: 'M5 Pro',
    });
  // Firm, and best.
  assert.equal(
    text(GEMMA, 1),
    'Gemma 4 at load 0.1 to 0.25: about 2.1¢ per hour serving. 374 readings (62 h). Best at this load.',
  );
  // Firm, not best: Gemma pays more at the same load.
  assert.equal(
    text(QWEN36, 2),
    'Qwen 3.6 at load 0.25 to 0.5: about 6.7¢ per hour serving. 57 readings (9.5 h).',
  );
  assert.equal(
    text(QWEN38, 2),
    'Qwen 3.8 at load 0.25 to 0.5: about 3.1¢ per hour serving. 59 readings (10 h).',
  );
  // Rough: too few readings to win a row.
  assert.equal(
    text(QWEN38, 3),
    'Qwen 3.8 at load 0.5 to 0.75: about 10¢ per hour serving. A rough guess: only 14 readings (2.5 h), 30 needed to count as best.',
  );
  assert.equal(
    text(GEMMA, 4),
    'Gemma 4 at load 0.75 to 1: about 7.3¢ per hour serving. A rough guess: only 22 readings (3.5 h), 30 needed to count as best. Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.',
  );
  // Borrowed from the same chip.
  assert.equal(
    text(GPT, 6),
    'GPT-OSS at load 1.5 to 2: about 1.4¢ per hour serving. From all M5 Pro Macs, any memory size. 333 readings (56 h). Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.',
  );
  // A dash with its reason: too few readings, borrowed or not; none at all.
  assert.equal(
    text(GEMMA, 5),
    'Gemma 4 at load 1 to 1.5: no number yet. Only 9 of 12 readings.',
  );
  assert.equal(
    text(GPT, 1),
    'GPT-OSS at load 0.1 to 0.25: no data. Not seen at this load lately, in all M5 Pro Macs, any memory size.',
  );
  assert.equal(
    text(GPT, 2),
    'GPT-OSS at load 0.25 to 0.5: no number yet. Only 7 of 12 readings, from all M5 Pro Macs, any memory size.',
  );
  assert.equal(
    text(QWEN36, 3),
    'Qwen 3.6 at load 0.5 to 0.75: no data. Not seen at this load lately.',
  );
  // Right now.
  assert.equal(
    text(GEMMA, 'now'),
    'Gemma 4 is at load 0.49 right now: about 7.2¢ per hour serving. 462 readings (77 h). Best right now.',
  );
  assert.equal(
    text(GPT, 'now'),
    'GPT-OSS is at load 3 right now: about 1.6¢ per hour serving. From all M5 Pro Macs, any memory size. 103 readings (17 h). Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.',
  );
  // Usual load.
  assert.equal(
    text(GEMMA, 'usual'),
    'Gemma 4: usual load 0.11 to 0.62. Where it sat in 9 of 10 hours this week.',
  );
  assert.equal(
    detailText({
      basis: 'pool',
      name: 'GPT-OSS',
      cell: cell(GPT, 'usual'),
      live: false,
    }),
    'GPT-OSS: no usual load yet. Load history has not arrived.',
  );
  assert.equal(
    text(GPT, 'usual'),
    'GPT-OSS: no usual load yet. It needs 24 hours of readings this week.',
  );
  // A model with no row in a class that has none of it.
  const bare = mock({ rows: publicRows(null, CELL), ids: [GEMMA] });
  assert.equal(
    detailText({ basis: 'pool', name: 'Gemma 4', cell: bare.rows[0].cells[0] }),
    'Gemma 4: no data. No Macs of your class run this model.',
  );
  // Without a chip name, the same-chip wording stays plain.
  assert.equal(
    detailText({ basis: 'pool', name: 'GPT-OSS', cell: cell(GPT, 6) }),
    'GPT-OSS at load 1.5 to 2: about 1.4¢ per hour serving. From Macs of the same chip, any memory size. 333 readings (56 h). Less than at a lower load: load counts requests, not their size, and busier hours can bring smaller requests.',
  );
});

test('a screen reader hears the number, the load and what kind it is', () => {
  const t = mock();
  const at = (id, row) =>
    (row === 'now'
      ? t.now
      : row === 'usual'
        ? t.usual
        : t.rows.find((r) => r.bin === row).cells
    ).find((c) => c.model === id);
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 1)),
    'Gemma 4, load 0.1 to 0.25: 2.1¢ per hour serving, best',
  );
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 3)),
    'Gemma 4, load 0.5 to 0.75: 8.8¢ per hour serving',
  );
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 4)),
    'Gemma 4, load 0.75 to 1: 7.3¢ per hour serving, rough guess, 3.5 h of data',
  );
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 5)),
    'Gemma 4, load 1 to 1.5: no number',
  );
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 'now')),
    'Gemma 4, right now: 7.2¢ per hour serving, best',
  );
  assert.equal(
    cellLabel('Gemma 4', at(GEMMA, 'usual')),
    'Gemma 4, usual load: 0.11 to 0.62',
  );
  assert.equal(
    cellLabel('GPT-OSS', at(GPT, 'usual')),
    'GPT-OSS, usual load: not enough data',
  );
});

test('pay (in cents) and hours read the same everywhere', () => {
  assert.equal(payText(0.0722), '7.2¢');
  assert.equal(payText(0.00261), '0.3¢');
  assert.equal(payText(1.2346), '123¢');
  assert.equal(payText(12.345), '1235¢');
  assert.deepEqual([1, 2, 3, 5, 10, 58].map(hoursText), [
    '30 minutes',
    '1 hour',
    '1.5 hours',
    '2.5 hours',
    '5 hours',
    '29 hours',
  ]);
});

test('the columns read each model’s one name; the quantization only where two would read alike', () => {
  const labels = {
    [GEMMA]: 'Gemma 4 26B',
    [GPT]: 'GPT-OSS 20B',
    [QWEN36]: 'Qwen 3.6 35B A3B',
    [QWEN38]: 'Qwen 3.8 27B',
    a: 'Qwen 3.5 9B',
    b: 'Qwen 3.5 35B A3B',
    d: 'NVIDIA Nemotron 3.5 Lightning',
    'gemma-4-26b-8bit': 'Gemma 4 26B',
    'gemma-4-26b-qat-4bit': 'Gemma 4 26B',
  };
  const label = (id) => labels[id];
  // The 1.62 review: "Gemma 4" here, "Gemma 4 26B" in the table above it.
  assert.deepEqual(columnNames(IDS, label), {
    [GEMMA]: 'Gemma 4 26B',
    [GPT]: 'GPT-OSS 20B',
    [QWEN36]: 'Qwen 3.6 35B A3B',
    [QWEN38]: 'Qwen 3.8 27B',
  });
  assert.deepEqual(columnNames([GEMMA, 'a', 'b'], label), {
    [GEMMA]: 'Gemma 4 26B',
    a: 'Qwen 3.5 9B',
    b: 'Qwen 3.5 35B A3B',
  });
  // Two variants that read alike: each with its quantization.
  assert.deepEqual(
    columnNames(['gemma-4-26b-8bit', 'gemma-4-26b-qat-4bit'], label),
    {
      'gemma-4-26b-8bit': 'Gemma 4 26B 8-bit',
      'gemma-4-26b-qat-4bit': 'Gemma 4 26B QAT 4-bit',
    },
  );
  // One of them alone: the plain name.
  assert.deepEqual(columnNames(['gemma-4-26b-qat-4bit'], label), {
    'gemma-4-26b-qat-4bit': 'Gemma 4 26B',
  });
  assert.deepEqual(columnNames(['d'], label), {
    d: 'NVIDIA Nemotron 3.5 Lightning',
  });
  assert.deepEqual(columnNames([], label), {});
});

test("the columns: the viewer's pick, else what this Mac serves, then the most readings; four at most", () => {
  const weights = { a: 10, b: 500, c: 40, d: 300, e: 0, f: 20 };
  const weight = (id) => weights[id];
  const candidates = ['a', 'b', 'c', 'd', 'e', 'f'];
  assert.deepEqual(pickColumns({ candidates, weight, serving: [] }), [
    'b',
    'd',
    'c',
    'f',
  ]);
  assert.deepEqual(pickColumns({ candidates, weight, serving: ['a'] }), [
    'a',
    'b',
    'd',
    'c',
  ]);
  assert.deepEqual(pickColumns({ candidates, weight, serving: ['e', 'a'] }), [
    'a',
    'e',
    'b',
    'd',
  ]);
  // A pick sticks, minus anything no longer on offer, in the viewer's order.
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], saved: ['f', 'zz', 'a'] }),
    ['f', 'a'],
  );
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], saved: ['zz'] }),
    ['b', 'd', 'c', 'f'],
  );
  assert.deepEqual(
    pickColumns({
      candidates,
      weight,
      serving: [],
      saved: ['a', 'b', 'c', 'd', 'e', 'f'],
    }),
    ['a', 'b', 'c', 'd'],
  );
  // A link to a model puts it first, and the table stays four wide.
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], focus: 'e' }),
    ['e', 'b', 'd', 'c'],
  );
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], focus: 'b' }),
    ['b', 'd', 'c', 'f'],
  );
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], focus: 'nope' }),
    ['b', 'd', 'c', 'f'],
  );
  // The default columns are the models the shown source has numbers for, when there are any.
  const has = (id) => ['c', 'f'].includes(id);
  assert.deepEqual(pickColumns({ candidates, weight, serving: [], has }), [
    'c',
    'f',
  ]);
  assert.deepEqual(pickColumns({ candidates, weight, serving: ['a'], has }), [
    'c',
    'f',
  ]);
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], has: () => false }),
    ['b', 'd', 'c', 'f'],
  );
  // A pick or a link still shows a model the source has nothing for.
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], has, saved: ['a', 'c'] }),
    ['a', 'c'],
  );
  assert.deepEqual(
    pickColumns({ candidates, weight, serving: [], has, focus: 'a' }),
    ['a', 'c', 'f'],
  );
  assert.deepEqual(pickColumns({ candidates: ['a'], weight, serving: [] }), [
    'a',
  ]);
  assert.deepEqual(pickColumns({ candidates: [], weight, serving: ['x'] }), []);
  assert.equal(MAX_COLUMNS, 4);
});

test("models on offer: those with rows, less those this Mac can't run unless it has run them", () => {
  const pool = publicRows(zonesOf(), CELL);
  const own = ownRows({
    at: 1,
    from: 0,
    to: 2,
    models: {
      mine: bins([5, 0, 0, 0, 0, 0, 0, 0], [0.1, N, N, N, N, N, N, N]),
    },
  });
  const view = {
    status: 'ok',
    models: [
      { id: GPT, fits: false },
      { id: GEMMA, fits: true },
      { id: 'mine', fits: false },
    ],
  };
  assert.deepEqual(
    candidateIds({ pool, own: new Map(), view }).sort(),
    [GEMMA, QWEN36, QWEN38].sort(),
  );
  assert.deepEqual(
    candidateIds({ pool, own, view }).sort(),
    [GEMMA, QWEN36, QWEN38, 'mine'].sort(),
  );
  // Until the view loads nothing is filtered.
  assert.equal(candidateIds({ pool, own: new Map(), view: null }).length, 4);
  assert.equal(
    candidateIds({ pool, own: new Map(), view: { ...view, status: 'waiting' } })
      .length,
    4,
  );
  assert.equal(weightOf(pool.get(GEMMA)), 374 + 462 + 90 + 22 + 9 + 5 + 3);
  assert.equal(weightOf(undefined), 0);
});

test("Your Mac's report is read defensively", () => {
  const edges = [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2];
  const good = {
    at: 10,
    from: 0,
    to: 10,
    edges,
    models: {
      m: { bins: bins([4, 0, 0, 0, 0, 0, 0, 0], [0.05, N, N, N, N, N, N, N]) },
    },
  };
  assert.deepEqual(readOwnReport(good).models.m[0], [4, 0.05]);
  // Not ours: other bins, no range, not an object.
  assert.equal(readOwnReport({ ...good, edges: [0, 1, 2] }), null);
  assert.equal(
    readOwnReport({ ...good, edges: edges.map((e) => e + 0.01) }),
    null,
  );
  assert.equal(readOwnReport({ ...good, to: 0 }), null);
  assert.equal(readOwnReport({ ...good, at: 'x' }), null);
  assert.equal(readOwnReport({ ...good, models: [] }), null);
  assert.equal(readOwnReport(null), null);
  assert.equal(readOwnReport([]), null);
  // A model with the wrong number of bins is left out; a bad bin is empty.
  const odd = readOwnReport({
    ...good,
    models: {
      short: { bins: [[1, 0.1]] },
      nobins: {},
      junk: {
        bins: [
          [4, 0.05],
          'x',
          [-1, 0.1],
          [NaN, 1],
          [2, -1],
          [3, 'a'],
          [2, 0.2],
          [0, N],
        ],
      },
    },
  });
  assert.deepEqual(Object.keys(odd.models), ['junk']);
  assert.deepEqual(odd.models.junk, [
    [4, 0.05],
    [0, N],
    [0, N],
    [0, N],
    [2, N],
    [3, N],
    [2, 0.2],
    [0, N],
  ]);
  assert.equal(ownDays({ at: 1, from: 0, to: 30 * 86400 + 5, models: {} }), 30);
  assert.equal(ownDays({ at: 1, from: 0, to: 60, models: {} }), 1);
  assert.equal(ownDays(null), 30);
});

test('Your Mac starts at the Oct 25 spam fix: older pay never sets a band', () => {
  const day = 86400;
  assert.equal(ownStart(PAY_EPOCH - 30 * day), PAY_EPOCH);
  assert.equal(ownStart(PAY_EPOCH + day), PAY_EPOCH + day);
  const cut = { at: 1, from: PAY_EPOCH, to: PAY_EPOCH + 2 * day, models: {} };
  assert.equal(ownSpan(cut), 'fix');
  assert.equal(ownSpan(cut, true), 'fix');
  const later = {
    at: 1,
    from: PAY_EPOCH + day,
    to: PAY_EPOCH + 8 * day,
    models: {},
  };
  assert.equal(ownSpan(later), 7);
  assert.equal(ownSpan(later, true), null);
  assert.equal(
    sourceText('own', 'fix'),
    'Paid credits on this Mac, since Darkbloom’s Oct 25 spam fix.',
  );
  assert.equal(
    sourceText('own', null),
    'Paid credits on this Mac, all history.',
  );
});

test('axis ticks: at most five steps, on round numbers', () => {
  assert.deepEqual(yTicks(0), [0, 0.005, 0.01, 0.015]);
  assert.deepEqual(yTicks(0.102), [0, 0.025, 0.05, 0.075, 0.1, 0.125]);
  assert.deepEqual(yTicks(0.09), [0, 0.02, 0.04, 0.06, 0.08, 0.1]);
  assert.deepEqual(yTicks(0.3), [0, 0.1, 0.2, 0.3, 0.4]);
  assert.deepEqual(yTicks(1.2), [0, 0.5, 1, 1.5]);
  assert.deepEqual(yTicks(30), [0, 10, 20, 30, 40]);
  for (const max of [0, 0.004, 0.0123, 0.07, 0.49, 2, 7.5, 99, 1234]) {
    const ticks = yTicks(max);
    assert.ok(ticks.length >= 2 && ticks.length <= 7, String(max));
    assert.ok(ticks[ticks.length - 1] >= max, String(max));
  }
});

test('the chart draws firm numbers only as steps, joined where neighbours', () => {
  const plan = chartPlan(mock());
  assert.equal(plan.empty, false);
  const steps = (model) => plan.steps.filter((s) => s.model === model);
  // Gemma: bins 1 to 3 are firm; the first and the fifth rest on too few readings to win, so
  // they are left to the curve (the table still shows them gray).
  assert.deepEqual(
    steps(0).map((s) => s.bin),
    [1, 2, 3],
  );
  // GPT-OSS is the same chip's row: never firm, so no steps, only its curve.
  assert.deepEqual(steps(1), []);
  assert.equal(plan.joins.filter((j) => j.model === 0).length, 2);
  for (const s of plan.steps) assert.ok(s.x0 < s.x1 && s.y >= 0 && s.y <= 1);
  // No fits given, no curves; a ring only where a model's load now sits on a firm step.
  assert.deepEqual(plan.curves, []);
  assert.deepEqual(
    plan.rings.map((r) => [r.model, r.usd]),
    [
      [0, 0.0722],
      [2, 0.00261],
      [3, 0.0306],
    ],
  );
  assert.deepEqual(
    plan.xTicks.map((t) => t.load),
    [0, 0.1, 0.25, 0.5, 1, 2, 4],
  );
});

test('the line of best fit: the curve shape, the exponent pulled toward the shared one', () => {
  assert.equal(fitCurve([]), null);
  assert.equal(fitCurve([{ load: 0.3, usd: 0, hours: 5 }]), null);
  // One point: the exponent stays the shared one and the level passes through the point.
  const one = fitCurve([{ load: 0.3, usd: 0.08, hours: 2 }]);
  assert.ok(Math.abs(one.exponent - FIT.exponent) < 1e-9);
  assert.ok(Math.abs(fitAt(one, 0.3) - 0.08) < 1e-9);
  // Points on an exact curve with another exponent: the fit bends part way toward it (the
  // shared exponent weighs as much as the numbers), and still lands near the truth mid-range.
  const truth = (l) => 0.2 * (l + FIT.floor) ** 0.9;
  const pts = [0.05, 0.2, 0.4, 0.6, 0.9, 1.3, 1.8].map((load) => ({
    load,
    usd: truth(load),
    hours: 200,
  }));
  const f = fitCurve(pts);
  assert.ok(f.exponent > 0.65 && f.exponent < 0.8, String(f.exponent));
  assert.ok(Math.abs(fitAt(f, 1) - truth(1)) / truth(1) < 0.02);
  // Many hours near $0 at the lowest load barely move it: the fit weighs pay, not hours.
  const low = fitCurve([...pts, { load: 0.02, usd: 0.0005, hours: 2000 }]);
  assert.ok(Math.abs(fitAt(low, 1) - fitAt(f, 1)) / fitAt(f, 1) < 0.05);
  // Flat from load 2.
  assert.equal(fitAt(f, 3.5), fitAt(f, 2));
});

test('fit points: bins in hours, the same chip at half weight, the Manager curve as a prior', () => {
  const rows = publicRows(zonesOf(), CELL);
  const gemma = fitPoints([{ rows: rows.get(GEMMA), perHour: 6 }]);
  // Gemma's class row has readings in all eight bins.
  assert.equal(gemma.length, 8);
  assert.ok(Math.abs(gemma[2].hours - 462 / 6) < 1e-9);
  const gpt = fitPoints([{ rows: rows.get(GPT), perHour: 6 }]);
  // The chip's row: 7 windows at 0.25 to 0.5 count 7 / 6 / 2 hours.
  assert.ok(Math.abs(gpt[0].hours - 7 / 12) < 1e-9);
  const withPrior = fitPoints([], () => 0.05);
  // One prior point per band up to load 2 (the open last band's middle is past it).
  assert.equal(withPrior.length, 7);
  assert.ok(withPrior.every((p) => p.hours === FIT.priorHours));
});

test('the readout: firm numbers where the band has one, the fit elsewhere', () => {
  const table = mock();
  const fits = table.ids.map(() => ({ level: 0.1, exponent: 0.6, hours: 10 }));
  const at = readAt(table, fits, 0.4);
  const gemma = at.find((r) => r.model === GEMMA);
  assert.deepEqual([gemma.usd, gemma.measured], [0.0722, true]);
  const gpt = at.find((r) => r.model === GPT);
  assert.equal(gpt.measured, false);
  assert.ok(Math.abs(gpt.usd - fitAt(fits[1], 0.4)) < 1e-12);
  // The pointer's position and the load agree with the bar's scale.
  for (const load of [0, 0.1, 0.5, 1, 2, 4]) {
    const plan = chartPlan(table, fits);
    const x = plan.xTicks.find((t) => t.load === load)?.x;
    if (x !== undefined) assert.ok(Math.abs(loadAtPosition(x) - load) < 1e-9);
  }
  const plan = chartPlan(table, fits);
  assert.equal(plan.curves.length, table.ids.length);
  assert.ok(plan.curves.every((c) => c.points.length === 49));
});

test('Your Mac is the default once this Mac has its own curve for any model', () => {
  const c = (periods) => ({
    level: 0.1,
    exponent: 0.6,
    hours: periods / 2,
    periods,
  });
  assert.equal(defaultBasis(null), 'pool');
  assert.equal(defaultBasis({}), 'pool');
  assert.equal(defaultBasis({ [GPT]: c(7) }), 'pool');
  assert.equal(defaultBasis({ [GEMMA]: c(600) }), 'own');
  assert.equal(defaultBasis({ [GEMMA]: c(600), [GPT]: c(7) }), 'own');
  assert.equal(defaultBasis({ [GEMMA]: c(600), [GPT]: c(8) }), 'own');
  assert.equal(hasOwnCurve({ [GPT]: c(8) }, GPT), true);
  assert.equal(hasOwnCurve({ [GPT]: c(8) }, GEMMA), false);
});

test('nothing to chart is said, not drawn', () => {
  const empty = chartPlan(mock({ ids: [], rows: new Map() }));
  assert.equal(empty.empty, true);
  assert.deepEqual(empty.steps, []);
  assert.ok(empty.ticks.length >= 2);
  const none = chartPlan(mock({ ids: [GEMMA], rows: new Map() }));
  assert.equal(none.empty, true);
  assert.deepEqual(none.rings, []);
});

test('with no models there is no table to speak of, and nothing breaks', () => {
  const t = mock({ ids: [] });
  assert.deepEqual(t.ids, []);
  assert.equal(t.answer, null);
  assert.equal(t.anyBest, false);
  assert.equal(t.rows.length, 7);
  assert.ok(t.rows.every((r) => r.cells.length === 0));
});

test('a column head wraps between a name and its size, never inside a name', () => {
  assert.equal(headText('Gemma 4'), 'Gemma\u00a04');
  assert.equal(headText('GPT-OSS'), 'GPT\u2011OSS');
  assert.equal(headText('Gemma 4 26B'), 'Gemma\u00a04 26B');
  assert.equal(headText('Qwen 3.5 9B'), 'Qwen\u00a03.5 9B');
  assert.equal(
    headText('Qwen 3.6 35B A3B VL MTP'),
    'Qwen\u00a03.6 35B A3B\u00a0VL\u00a0MTP',
  );
  assert.equal(headText('Llama'), 'Llama');
  assert.equal(headText(''), '');
});

const expected = (usdPerHour, over = {}) => ({
  usdPerHour,
  low: usdPerHour / 3,
  high: usdPerHour * 3,
  tier: 'own',
  label: 'Your recent pay',
  switchable: true,
  windowMinutes: 1440,
  asOf: BUILT,
  change: null,
  ...over,
});

test('drops (Andrew, Oct 27): a band that pays less than a lower one stays as measured and is marked', () => {
  const rows = (bins) => ({ bins, borrowed: false });
  // Qwen 3.5 9B on Andrew's Mac since Oct 25: 18.8¢ at 0.1 to 0.25 (24 half-hours), 2.3¢ at
  // 0.25 to 0.5 (7): the busier hours were floods of small requests.
  const nine = drops(
    rows([
      [1, 0.1609],
      [24, 0.1884],
      [7, 0.0226],
      [0, null],
      [0, null],
      [0, null],
      [0, null],
      [0, null],
    ]),
    'own',
  );
  assert.deepEqual(
    nine.bins.map(([, u]) => u),
    [0.1609, 0.1884, 0.0226, null, null, null, null, null],
  );
  assert.deepEqual(nine.drops, [
    false,
    false,
    true,
    false,
    false,
    false,
    false,
    false,
  ]);
  // Rising already: the same rows back.
  const up = rows([
    [40, 0.01],
    [40, 0.02],
    [40, 0.03],
    [0, null],
    [0, null],
    [0, null],
    [0, null],
    [0, null],
  ]);
  assert.equal(drops(up, 'own'), up);
  // A number too thin to show takes no part: 2 half-hours at 0.1¢ under a 4 half-hour floor.
  const thin = rows([
    [40, 0.01],
    [40, 0.03],
    [2, 0.001],
    [40, 0.04],
    [0, null],
    [0, null],
    [0, null],
    [0, null],
  ]);
  assert.equal(drops(thin, 'own'), thin);
  assert.equal(drops(undefined, 'own'), undefined);
});

test('expected pay: Right now shows it in place of a measured band, and the load bands stay measured', () => {
  // Gemma 1.2¢ an hour from this Mac's recent pay, Qwen 3.8 0.4¢ from Macs like yours.
  const t = mock({
    expected: [expected(0.012), null, null, expected(0.004, { tier: 'class' })],
  });
  const now = (id) => t.now.find((c) => c.model === id);
  assert.equal(now(GEMMA).estimate, 0.012);
  assert.equal(now(QWEN38).estimate, 0.004);
  assert.equal(now(GPT).estimate, null);
  // The band rows are what was measured, as before: no estimate anywhere in them.
  assert.ok(t.rows.every((r) => r.cells.every((c) => c.estimate === null)));
  assert.deepEqual(mock().rows, t.rows);
  assert.equal(t.anyEstimate, true);
  assert.equal(mock().anyEstimate, false);
  // Best now is the larger expected pay of two, never the measured band's number.
  assert.deepEqual(winners(t.now), [GEMMA]);
  assert.deepEqual(t.answer, { winners: [GEMMA], usd: 0.012 });
  // The rough network tier is shown but never named best.
  const rough = mock({
    expected: [
      expected(0.002),
      null,
      null,
      expected(0.5, { tier: 'network', switchable: false }),
    ],
  });
  assert.deepEqual(winners(rough.now), []);
  assert.equal(rough.answer, null);
});

test('expected pay: the words say what the number stands on, with its range', () => {
  const t = mock({
    expected: [
      expected(0.012),
      null,
      null,
      expected(0.004, { tier: 'class', change: 'down' }),
    ],
  });
  const now = (id) => t.now.find((c) => c.model === id);
  assert.equal(
    detailText({ basis: 'pool', name: 'Gemma 4', cell: now(GEMMA) }),
    'Gemma 4: about 1.2¢ per hour serving over the next hour (0.4 to 3.6¢), from what your Mac was paid on it over the last 3 and 24 hours. It is at load 0.49.',
  );
  assert.equal(
    detailText({ basis: 'own', name: 'Qwen 3.8', cell: now(QWEN38) }),
    'Qwen 3.8: about 0.4¢ per hour serving over the next hour (0.1 to 1.2¢), from what Macs like yours are being paid on it now, priced by tokens. It has been falling. It is at load 0.4.',
  );
  assert.equal(
    cellLabel('Gemma 4', now(GEMMA)),
    'Gemma 4, right now: about 1.2¢ per hour serving, expected, 0.4 to 3.6¢, best',
  );
});

test('expected pay: the chart rings sit at it; one above the measured lines is pinned at the top', () => {
  // Gemma's lines reach 8.8¢; a 0.9¢ ring sits at its value, a 90¢ ring is pinned at the top and
  // the axis stays set by the lines (Andrew, Oct 27: one high ring squashed every line).
  const plan = chartPlan(
    mock({ expected: [expected(0.009), null, null, null] }),
  );
  const ring = plan.rings.find((r) => r.model === 0);
  assert.equal(ring.usd, 0.009);
  assert.equal(ring.above, false);
  const high = chartPlan(mock({ expected: [expected(0.9), null, null, null] }));
  const top = high.rings.find((r) => r.model === 0);
  assert.equal(top.above, true);
  assert.equal(top.y, 1);
  assert.equal(high.yMax, plan.yMax);
  assert.ok(high.yMax < 0.2);
});

test('the chart draws an estimate function as the dotted line, and reads it', () => {
  const t = mock();
  const curve = (load) => 0.01 + load * 0.02;
  const plan = chartPlan(t, [null, null, null, curve]);
  assert.equal(plan.curves.length, 1);
  assert.equal(plan.curves[0].model, 3);
  const r = readAt(t, [null, null, null, curve], 1.7).find(
    (x) => x.model === QWEN38,
  );
  assert.deepEqual(r, {
    model: QWEN38,
    usd: 0.01 + 1.7 * 0.02,
    measured: false,
  });
});

// -- Demand per Mac (Andrew, Oct 27: option C) ---------------------------------------------------
// A Your Mac report as native/demand_baselines.compare sends it with prices and the network
// file: Qwen 3.5 9B pays more as demand per Mac rises, where by request load it fell.
const NINE = 'Qwen3.5-9B';
const worthReport = (at = PAY_EPOCH + 2 * 86400) => ({
  at,
  from: PAY_EPOCH,
  to: at,
  edges: [...PAY_ZONE_BIN_EDGES],
  models: {
    [NINE]: {
      bins: bins(
        [1, 24, 7, 0, 0, 0, 0, 0],
        [0.16, 0.188, 0.023, N, N, N, N, N],
      ),
    },
  },
  worth: {
    edges: [0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16],
    models: {
      [NINE]: {
        bins: bins(
          [0, 0, 2, 12, 12, 6, 0, 0],
          [N, N, 0.01, 0.023, 0.04, 0.18, N, N],
        ),
        now: { usd: 0.014, at: at - 3 * 3600 },
        usual: { lo: 0.008, hi: 0.03, hours: 40 },
      },
      [GEMMA]: {
        bins: bins([0, 0, 0, 0, 0, 0, 0, 0], [N, N, N, N, N, N, N, N]),
        now: null,
        usual: null,
      },
    },
  },
});

test('demand per Mac: Your Mac reads its rows, its level now and its usual level', () => {
  assert.deepEqual([...WORTH_EDGES], WORTH_AXIS.edges);
  assert.deepEqual(
    [...WORTH_EDGES],
    [0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16],
  );
  const report = readOwnReport(worthReport());
  assert.equal(ownAxis(report), WORTH_AXIS);
  assert.deepEqual(ownRows(report).get(NINE).bins[5], [6, 0.18]);
  assert.deepEqual(report.worth.now[NINE], {
    usd: 0.014,
    at: report.at - 3 * 3600,
  });
  assert.equal(report.worth.now[GEMMA], undefined);
  const levels = ownLevels(report, report.at);
  assert.equal(levels.now(NINE), 0.014);
  assert.deepEqual(levels.usual(NINE), { lo: 0.008, hi: 0.03, hours: 40 });
  // The file's newest hour stops saying now after 5 hours.
  assert.equal(ownLevels(report, report.at + 3 * 3600).now(NINE), null);
  // Without the side, or with other edges, request load as before.
  const plain = worthReport();
  delete plain.worth;
  assert.equal(ownAxis(readOwnReport(plain)), LOAD_AXIS);
  assert.deepEqual(
    ownRows(readOwnReport(plain)).get(NINE).bins[1],
    [24, 0.188],
  );
  assert.equal(ownLevels(readOwnReport(plain), 0), undefined);
  const odd = worthReport();
  odd.worth.edges[1] = 0.003;
  assert.equal(readOwnReport(odd).worth, undefined);
});

test('demand per Mac: the table, its words and its chart are on that axis', () => {
  const report = readOwnReport(worthReport());
  const t = buildTable({
    ids: [NINE],
    rows: ownRows(report),
    basis: 'own',
    view: null,
    now: report.at,
    axis: ownAxis(report),
    levels: ownLevels(report, report.at),
  });
  assert.equal(t.axis, WORTH_AXIS);
  // 9B pays more at each higher demand: 1, 2.3, 4 and 18 cents.
  assert.deepEqual(
    t.grid[0].map((c) => (shown(c) ? c.usd : null)),
    [null, null, null, 0.023, 0.04, 0.18, null, null],
  );
  assert.ok(t.grid[0].every((c) => !c.drop));
  assert.equal(t.now[0].load, 0.014);
  assert.equal(t.now[0].cell.usd, 0.023); // 1.4 cents is in 1 to 2 cents
  assert.deepEqual(t.usual[0].usual, { lo: 0.008, hi: 0.03, hours: 40 });
  assert.deepEqual(
    [0, 1, 2, 3, 4, 5, 6, 7].map((b) => bandName(b, WORTH_AXIS)),
    [
      'under 0.25¢',
      '0.25 to 0.5¢',
      '0.5 to 1¢',
      '1 to 2¢',
      '2 to 4¢',
      '4 to 8¢',
      '8 to 16¢',
      '16¢ or more',
    ],
  );
  assert.equal(usualText(t.usual[0].usual, WORTH_AXIS), '0.8–3¢');
  const words = (row, over = {}) =>
    detailText({
      basis: 'own',
      name: 'Qwen 3.5 9B',
      cell:
        row === 'usual'
          ? t.usual[0]
          : row === 'now'
            ? t.now[0]
            : t.rows.find((r) => r.bin === row).cells[0],
      days: 'fix',
      axis: WORTH_AXIS,
      ...over,
    });
  assert.equal(
    words(5),
    'Qwen 3.5 9B at demand 4 to 8¢: about 18¢ per hour serving. A rough guess: only 3 hours on your Mac, 5 hours needed to count as best.',
  );
  assert.equal(
    words('now'),
    'Qwen 3.5 9B is at demand 1.4¢ right now: about 2.3¢ per hour serving. 6 hours on your Mac.',
  );
  assert.equal(
    words('usual'),
    'Qwen 3.5 9B: usual demand 0.8 to 3¢. Where it sat in 9 of 10 hours this week.',
  );
  assert.equal(
    cellLabel(
      'Qwen 3.5 9B',
      t.rows.find((r) => r.bin === 4).cells[0],
      'own',
      WORTH_AXIS,
    ),
    'Qwen 3.5 9B, demand 2 to 4¢: 4.0¢ per hour serving',
  );
  assert.equal(
    explainText('own', WORTH_AXIS),
    'Pay per hour serving this Mac earned with each model, by demand. Demand is what a model’s requests are worth per Mac serving it, an hour, at list price.',
  );
  // The chart: steps at the demand bins' positions, the ring at demand now, ticks in cents.
  const plan = chartPlan(t);
  assert.deepEqual(
    plan.xTicks.map((x) => x.load),
    [0, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.32],
  );
  assert.equal(plan.xTicks.at(-1).x, 1);
  const step = plan.steps.find((s) => s.bin === 4);
  assert.equal(step.x0, WORTH_AXIS.position(0.02));
  assert.equal(plan.rings[0].x, WORTH_AXIS.position(0.014));
  assert.ok(Math.abs(WORTH_AXIS.at(WORTH_AXIS.position(0.03)) - 0.03) < 1e-12);
  assert.deepEqual(
    readAt(t, [], 0.03).map((r) => r.usd),
    [0.04],
  );
});

test('the table leaves out demand rows with no number at either end, never one in between', () => {
  const row = (bin, ...kinds) => ({
    bin,
    cells: kinds.map((kind) => ({ cell: kind ? { kind } : null })),
  });
  const rows = [
    row(1, null, 'few'),
    row(2, 'rough', null),
    row(3, null, null),
    row(4, 'firm', 'few'),
    row(5, 'none', null),
  ];
  assert.deepEqual(
    shownRows(rows).map((r) => r.bin),
    [2, 3, 4],
  );
  // Nothing to show anywhere: every row, as before.
  const blank = [row(1, null), row(2, 'few')];
  assert.equal(shownRows(blank), blank);
});

test('Your Mac fills a thin row from its pay per unit of demand, one row past what it ran at, never above its best row', () => {
  // Demand rows: measured at 1-2c (5 h) and 2-4c (6 h), 4-8c too few half-hours.
  const rows = {
    bins: bins([0, 0, 0, 10, 12, 3, 0, 0], [N, N, N, 0.04, 0.2, 0.22, N, N]),
    borrowed: false,
    perLevel: 6,
  };
  const at = (bin) => cellOf(rows, bin, 'own', WORTH_AXIS);
  // Measured rows are untouched.
  assert.equal(at(3).filled, undefined);
  assert.equal(at(3).usd, 0.04);
  // One row below what it ran at: rate x the row's level (0.5-1c, middle ~0.71c).
  assert.equal(at(2).kind, 'rough');
  assert.equal(at(2).filled, true);
  assert.ok(Math.abs(at(2).usd - 6 * Math.sqrt(0.005 * 0.01)) < 1e-9);
  // A row it ran at with too few half-hours is filled too.
  assert.equal(at(5).filled, true);
  // One row above: capped at the best measured row (0.2), not 6 x 11c.
  assert.equal(at(6).usd, 0.2);
  // Two or more rows out: no number.
  assert.equal(at(1).kind, 'none');
  assert.equal(at(7).kind, 'none');
  // No rate, Macs like yours, or no axis: as before.
  assert.equal(cellOf({ ...rows, perLevel: undefined }, 2, 'own', WORTH_AXIS).kind, 'none');
  assert.equal(cellOf(rows, 2, 'pool', WORTH_AXIS).kind, 'none');
  assert.equal(cellOf(rows, 2, 'own').kind, 'none');
  assert.equal(fillOf({ ...rows, borrowed: true }, 2, WORTH_AXIS), null);
  assert.equal(rowLevel(WORTH_AXIS, 7), 0.16 * 1.4);
  assert.equal(rowLevel(LOAD_AXIS, 0), 0.05);
});

test('a filled number is read from the report, never best, and says it is an estimate', () => {
  const report = readOwnReport({
    at: BUILT,
    from: BUILT - 30 * 86400,
    to: BUILT,
    edges: [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2],
    models: {
      [GEMMA]: { bins: bins([0, 0, 20, 0, 0, 0, 0, 0], [N, N, 0.05, N, N, N, N, N]), perLevel: 0.1 },
      [QWEN36]: { bins: bins([0, 0, 0, 20, 0, 0, 0, 0], [N, N, N, 0.09, N, N, N, N]), perLevel: 'x' },
    },
  });
  assert.equal(report.perLevel[GEMMA], 0.1);
  assert.equal(report.perLevel[QWEN36], undefined);
  const rows = ownRows(report);
  assert.equal(rows.get(GEMMA).perLevel, 0.1);
  const t = buildTable({ ids: IDS, rows, basis: 'own', view: viewOf(), now: BUILT + 60 });
  // Gemma's 0.5-0.75 row is filled (one past 0.25-0.5), Qwen 3.6 measured there: no best,
  // since a filled number is rough and a row needs two firm ones.
  const row = t.rows.find((r) => r.bin === 3);
  const gemma = row.cells.find((c) => c.model === GEMMA);
  assert.equal(gemma.cell.filled, true);
  assert.equal(gemma.best, false);
  assert.equal(t.anyFilled, true);
  assert.equal(t.anyRough, false);
  assert.match(cellLabel('Gemma 4', gemma, 'own'), /estimate/);
  assert.match(
    detailText({ basis: 'own', name: 'Gemma 4', cell: gemma }),
    /an estimate\. Your Mac has not run it here/,
  );
});
