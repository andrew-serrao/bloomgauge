import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './glossary' ? './glossary.ts' : specifier,
      context,
    );
  },
});
const {
  CARDS,
  GROUPS,
  NO_QUERY,
  PAGE,
  defaultDir,
  filtered,
  pageText,
  rowsPath,
  sortedBy,
  validCounts,
  validFleetModels,
  validRows,
  demandLabel,
} = await import('./fleet.ts');
const d = (ratio) => ({
  load: 40,
  warm: 20,
  pressure: 2,
  typicalPressure: 1,
  ratio,
});
test('load labels: always a number against usual (glossary ×usual), never busy/quiet', () => {
  assert.deepEqual(demandLabel(d(2)), {
    text: '2.0× usual',
    tone: 'high',
  });
  assert.equal(demandLabel(d(1)).text, '1.0× usual');
  assert.equal(demandLabel(d(0.4)).text, '0.4× usual');
  assert.equal(demandLabel(null).text, 'No load reading');
  for (const r of [0.04, 0.4, 1, 2, null])
    assert.doesNotMatch(demandLabel(d(r)).text, /quiet|busy|demand/i);
  // The low tone matches the Pulse hint's "low" (below 0.5×), not 0.6×.
  assert.equal(demandLabel(d(0.55)).tone, 'normal');
  assert.equal(demandLabel(d(0.49)).tone, 'low');
  assert.equal(demandLabel(null).tone, 'unknown');
  assert.match(demandLabel(d(null)).text, /40 requests · 20 warm/);
});
test('model rollup validation', () => {
  assert(
    validFleetModels([
      { model: 'gemma', macs: ['a'], ratePerHour: 0.1, demand: d(2) },
      { model: 'q', macs: [], ratePerHour: null, demand: null },
    ]),
  );
  assert(
    !validFleetModels([
      { model: 'gemma', macs: 'a', ratePerHour: 0.1, demand: null },
    ]),
  );
  assert(
    !validFleetModels([
      { model: 'g', macs: [], ratePerHour: NaN, demand: null },
    ]),
  );
  assert(!validFleetModels(null));
});

const row = (over = {}) => ({
  installation: 'a'.repeat(32),
  name: 'Mac 1',
  local: false,
  url: 'https://m1.tail.ts.net:8443',
  status: 'connected',
  state: 'Serving',
  group: 'serving',
  reason: null,
  class: 'M1 Max · 64 GB',
  models: ['gemma'],
  modelCount: 1,
  ratePerHour: 0.1,
  rateWindowSeconds: 1800,
  knownInferenceUsd: 0.4,
  included: true,
  at: 1800000000,
  optimizer: 'demand',
  strategy: 'manager',
  ...over,
});
const page = (rows, over = {}) => ({
  at: 1,
  hours: 24,
  canManage: true,
  total: 500,
  matched: 500,
  offset: 0,
  limit: PAGE,
  sort: 'attention',
  rows,
  ...over,
});
const peer = (u) => typeof u === 'string' && u.startsWith('https://');

test('the table starts above twelve Macs and a page is twenty-five rows', () => {
  assert.equal(CARDS, 12);
  assert.equal(PAGE, 25);
  assert.deepEqual(
    [...GROUPS],
    ['serving', 'idle', 'starting', 'stopped', 'attention'],
  );
});
test('the rows request carries only what is set', () => {
  assert.equal(
    rowsPath(24, NO_QUERY),
    '/api/machines/rows?hours=24&sort=attention&limit=25',
  );
  const q = {
    sort: 'now',
    dir: 'asc',
    state: 'attention',
    q: ' studio 4 ',
    chip: 'M1 Max · 64 GB',
    model: 'gemma',
    offset: 50,
  };
  const url = new URL(rowsPath(168, q), 'http://x');
  assert.equal(url.pathname, '/api/machines/rows');
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    hours: '168',
    sort: 'now',
    limit: '25',
    dir: 'asc',
    offset: '50',
    state: 'attention',
    q: 'studio 4',
    chip: 'M1 Max · 64 GB',
    model: 'gemma',
  });
});
test('a header click flips its own column and starts a new one in its own direction', () => {
  assert.equal(defaultDir('now'), 'desc');
  assert.equal(defaultDir('name'), 'asc');
  const byPay = sortedBy({ ...NO_QUERY, offset: 75 }, 'pay');
  assert.deepEqual([byPay.sort, byPay.dir, byPay.offset], ['pay', 'desc', 0]);
  assert.equal(sortedBy(byPay, 'pay').dir, 'asc');
  assert.equal(sortedBy(sortedBy(byPay, 'pay'), 'pay').dir, 'desc');
  assert.equal(sortedBy(byPay, 'name').dir, 'asc');
});
test('filters and page text', () => {
  assert.equal(filtered(NO_QUERY), false);
  assert.equal(filtered({ ...NO_QUERY, q: '  ' }), false);
  for (const over of [
    { state: 'idle' },
    { q: 'a' },
    { chip: 'x' },
    { model: 'm' },
  ])
    assert.equal(filtered({ ...NO_QUERY, ...over }), true);
  assert.equal(pageText(0, 25, 500), '1–25 of 500');
  assert.equal(pageText(475, 25, 500), '476–500 of 500');
  assert.equal(pageText(0, 0, 0), '0 of 0');
});
test('counts validate', () => {
  const counts = { serving: 3, idle: 0, starting: 1, stopped: 0, attention: 2 };
  assert(validCounts(counts));
  assert(!validCounts({ ...counts, idle: -1 }));
  assert(!validCounts({ ...counts, serving: 1.5 }));
  assert(!validCounts({ serving: 1 }));
  assert(!validCounts(null));
});
test('a page of rows validates, and a row that opens an address needs a Tailscale one', () => {
  assert(
    validRows(
      page([
        row(),
        row({ state: null, status: 'connecting', group: 'starting' }),
      ]),
      24,
      peer,
    ),
  );
  assert(!validRows(page([row()]), 1, peer)); // another range
  assert(!validRows(page([row({ status: 'weird' })]), 24, peer));
  assert(!validRows(page([row({ group: 'nope' })]), 24, peer));
  assert(!validRows(page([row({ installation: 'x' })]), 24, peer));
  assert(!validRows(page([row({ ratePerHour: NaN })]), 24, peer));
  assert(!validRows(page([row({ models: [1] })]), 24, peer));
  assert(
    !validRows(
      page([row({ url: 'http://evil.example' })]),
      24,
      (u) => u === 'https://m1.tail.ts.net:8443',
    ),
  );
  assert(validRows(page([row({ local: true, url: null })]), 24, () => false));
  assert(!validRows(page([], { matched: 501 }), 24, peer));
  assert(!validRows(null, 24, peer));
});
