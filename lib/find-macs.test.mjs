import test from 'node:test';
import assert from 'node:assert/strict';

const {
  MAX_ADD,
  addBody,
  addLine,
  notReady,
  parseList,
  readJob,
  readyRows,
  selectAll,
  skippedLine,
  tickCap,
  toggle,
} = await import('./find-macs.ts');

const mac = (i, status = 'ready', port = 8443) => ({
  host: `mac-${i}`,
  url: status === 'ready' ? `https://mac-${i}.tail1.ts.net:${port}` : null,
  name: `mac-${i}`,
  chip: 'M1 Max',
  memoryGB: 64,
  installation: `${i}`.padStart(32, '0'),
  status,
  reason: status === 'ready' ? null : 'why',
});
const many = (n) => Array.from({ length: n }, (_, i) => mac(i + 1));

test('select all ticks the ready Macs, no more than one press adds or My Macs has room for', () => {
  assert.equal(tickCap(500), MAX_ADD);
  assert.equal(tickCap(7), 7);
  assert.equal(tickCap(-3), 0);
  assert.equal(selectAll(many(40), 500).size, 40);
  assert.equal(selectAll(many(250), 500).size, 100);
  assert.equal(selectAll(many(250), 30).size, 30);
  assert.equal(selectAll(many(5), 0).size, 0);
  // The first Macs in the list are the ones ticked.
  assert.ok(selectAll(many(250), 500).has('https://mac-100.tail1.ts.net:8443'));
  assert.ok(
    !selectAll(many(250), 500).has('https://mac-101.tail1.ts.net:8443'),
  );
  // Macs that are not ready are never ticked.
  const rows = [mac(1), mac(2, 'silent'), mac(3, 'added'), mac(4, 'duplicate')];
  assert.deepEqual(
    [...selectAll(rows, 50)],
    ['https://mac-1.tail1.ts.net:8443'],
  );
});

test('ticking one Mac stops at the cap and unticking always works', () => {
  let picked = new Set();
  for (const r of many(5)) picked = toggle(picked, r.url, 3);
  assert.equal(picked.size, 3);
  picked = toggle(picked, 'https://mac-1.tail1.ts.net:8443', 3);
  assert.equal(picked.size, 2);
  assert.equal(toggle(picked, 'https://mac-5.tail1.ts.net:8443', 3).size, 3);
});

test('the add request carries the ticked Macs in list order, with names the server accepts', () => {
  const rows = many(5);
  rows[2].name = 'x'.repeat(80);
  const picked = new Set([
    rows[3].url,
    rows[2].url,
    'https://not-listed.tail1.ts.net:8443',
  ]);
  const body = addBody(rows, picked);
  assert.equal(body.action, 'add-many');
  assert.deepEqual(
    body.peers.map((p) => p.url),
    [rows[2].url, rows[3].url],
  );
  assert.equal(body.peers[0].name.length, 48);
  assert.equal(
    addBody(many(150), selectAll(many(150), 500)).peers.length,
    MAX_ADD,
  );
});

test('only Macs with an address the page accepts count as ready', () => {
  const rows = [mac(1), { ...mac(2), url: 'http://mac-2.tail1.ts.net:8443' }];
  assert.equal(readyRows(rows).length, 1);
});

test('what was left out of the search is one line', () => {
  assert.equal(skippedLine(undefined), '');
  assert.equal(
    skippedLine({
      offline: 0,
      notMac: 0,
      otherAccount: 0,
      noAddress: 0,
      truncated: 0,
    }),
    '',
  );
  assert.equal(
    skippedLine({
      offline: 12,
      notMac: 1,
      otherAccount: 2,
      noAddress: 0,
      truncated: 0,
    }),
    'Not checked: 12 offline, 1 not a Mac, 2 on other accounts.',
  );
});

test('Macs that cannot be added are grouped by why, worst first', () => {
  const groups = notReady([
    mac(1, 'silent'),
    mac(2, 'refused'),
    mac(3, 'silent'),
    mac(4),
  ]);
  assert.deepEqual(
    groups.map((g) => [g.status, g.rows.length]),
    [
      ['refused', 1],
      ['silent', 2],
    ],
  );
});

test('how an add ended', () => {
  const row = (status) => ({ url: 'u', name: 'n', status, reason: null });
  assert.equal(addLine([row('added'), row('added')]), 'Added 2 Macs.');
  assert.equal(
    addLine([row('added'), row('already'), row('failed'), row('limit')]),
    'Added 1 Mac. 1 already in My Macs. 2 could not be added.',
  );
});

test('a pasted list takes an address with or without a name, on any line shape', () => {
  const { peers, bad } = parseList(
    [
      'Studio https://studio.tail1.ts.net:8443',
      'https://rack-2.tail1.ts.net:8443/  ',
      'rack-3.tail1.ts.net',
      'rack-4.tail1.ts.net:10000, Rack Four',
      '   ',
      'Rack-5 - HTTPS://RACK-5.TAIL1.TS.NET:443/path',
      'not an address',
      'https://example.com:8443',
      'https://rack-9.tail1.ts.net:80',
    ].join('\n'),
  );
  assert.deepEqual(peers, [
    { url: 'https://studio.tail1.ts.net:8443', name: 'Studio' },
    { url: 'https://rack-2.tail1.ts.net:8443' },
    { url: 'https://rack-3.tail1.ts.net:443' },
    { url: 'https://rack-4.tail1.ts.net:10000', name: 'Rack Four' },
    { url: 'https://rack-5.tail1.ts.net:443', name: 'Rack-5' },
  ]);
  assert.deepEqual(bad, [
    'not an address',
    'https://example.com:8443',
    'https://rack-9.tail1.ts.net:80',
  ]);
});

test('a reply that is not a job is ignored and unknown rows are dropped', () => {
  assert.equal(readJob(null), null);
  assert.equal(readJob({ job: null }), null);
  assert.equal(
    readJob({
      job: {
        id: 'x',
        kind: 'nope',
        state: 'done',
        total: 1,
        done: 1,
        rows: [],
      },
    }),
    null,
  );
  const job = readJob({
    job: {
      id: 'x',
      kind: 'discover',
      state: 'done',
      total: 2,
      done: 2,
      error: null,
      limit: 50,
      rows: [
        mac(1),
        { ...mac(2), status: 'from-a-later-build' },
        { status: 'ready' },
      ],
    },
  });
  assert.equal(job.rows.length, 1);
});

test('an add that listed Macs without names still lists them', () => {
  const row = (status, name) => ({
    url: 'https://a.tail1.ts.net:8443',
    name,
    status,
    reason: null,
  });
  const job = readJob({
    job: {
      id: 'x',
      kind: 'add',
      state: 'done',
      total: 2,
      done: 2,
      error: null,
      limit: 50,
      rows: [row('added', 'Rack 1'), row('failed', null), row('mystery', null)],
    },
  });
  assert.equal(job.rows.length, 2);
});
