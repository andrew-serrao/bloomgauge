// tools/table-age.mjs: the release-time check on the shipped pay tables (first-week change 5).
// It reads four files and counts days from a date it is given, so nothing here depends on the
// day the test runs. The last test reads the real files: their dates must be readable and the
// two copies of the pay zones must agree.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  DEFAULT_MAX_DAYS,
  TABLES,
  checkTables,
  formatReport,
  run,
  tableDay,
} from '../tools/table-age.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const at = (text) => new Date(`${text}T12:00:00Z`);

/** A folder with the four files, each carrying the date it is given. */
function folder(dates) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'table-age-'));
  const put = (file, text) => {
    fs.mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
    fs.writeFileSync(path.join(dir, file), text);
  };
  put(
    'lib/pay-zone-table.ts',
    `export const PAY_ZONE_TABLE_AS_OF = '${dates.zonesTs}';\n`,
  );
  put(
    'native/pay_zone_table.json',
    JSON.stringify({ asOf: dates.zonesJson ?? dates.zonesTs }),
  );
  put(
    'lib/model-usd-ranges.ts',
    `export const MODEL_USD_RANGES: {\n  built: string;\n} = {\n  built: '${dates.ranges}',\n};\n`,
  );
  put('native/shared-priors.json', JSON.stringify({ builtAt: dates.priors }));
  return dir;
}
const fresh = {
  zonesTs: '2026-10-08',
  ranges: '2026-10-08T10:16',
  priors: '2026-10-08',
};

test('a date reads as a real calendar day, with or without a time', () => {
  assert.equal(tableDay('2026-10-08'), Date.UTC(2026, 9, 8));
  assert.equal(tableDay('2026-10-08T10:16'), Date.UTC(2026, 9, 8));
  assert.equal(tableDay('2026-02-30'), null);
  assert.equal(tableDay('Oct 8'), null);
  assert.equal(tableDay('2026-10-081'), null);
  assert.equal(tableDay(null), null);
  assert.equal(tableDay(undefined), null);
});

test('four tables, each with a rebuild command, the pay zones in two files', () => {
  assert.deepEqual(
    TABLES.map((table) => table.file),
    [
      'lib/pay-zone-table.ts',
      'native/pay_zone_table.json',
      'lib/model-usd-ranges.ts',
      'native/shared-priors.json',
    ],
  );
  for (const table of TABLES) assert.ok(table.rebuild, table.file);
  assert.equal(DEFAULT_MAX_DAYS, 10);
});

test('tables inside the limit are fine, and the limit day itself is fine', () => {
  const dir = folder(fresh);
  for (const [now, age] of [
    ['2026-10-08', 0],
    ['2026-10-16', 8],
    ['2026-10-18', 10],
  ]) {
    const report = checkTables({ dir, now: at(now) });
    assert.deepEqual(report.problems, [], now);
    assert.deepEqual(
      report.rows.map((row) => [row.age, row.status]),
      Array(4).fill([age, 'ok']),
      now,
    );
  }
});

test('one day past the limit is old, for every table that shares the date', () => {
  const report = checkTables({ dir: folder(fresh), now: at('2026-10-19') });
  assert.deepEqual(
    report.rows.map((row) => row.status),
    ['old', 'old', 'old', 'old'],
  );
  assert.equal(report.problems.length, 4);
  assert.match(
    report.problems[0],
    /lib\/pay-zone-table\.ts is 11 days old \(limit 10\)/,
  );
});

test('only the table that is old is named', () => {
  const dir = folder({ ...fresh, ranges: '2026-10-01T09:00' });
  const report = checkTables({ dir, now: at('2026-10-16') });
  assert.deepEqual(
    report.rows.map((row) => row.status),
    ['ok', 'ok', 'old', 'ok'],
  );
  assert.deepEqual(report.problems, [
    'lib/model-usd-ranges.ts is 15 days old (limit 10)',
  ]);
});

test('a table with no readable date, or a date still to come, is a problem', () => {
  const dir = folder({ ...fresh, priors: 'last week' });
  fs.rmSync(path.join(dir, 'lib/model-usd-ranges.ts'));
  const report = checkTables({ dir, now: at('2026-10-16') });
  assert.deepEqual(
    report.rows.map((row) => row.status),
    ['ok', 'ok', 'unreadable', 'unreadable'],
  );
  const later = checkTables({
    dir: folder({ ...fresh, zonesTs: '2026-12-01' }),
    now: at('2026-10-16'),
  });
  assert.equal(later.rows[0].status, 'future');
  assert.ok(later.problems.some((p) => /has not happened yet/.test(p)));
});

test('the two copies of the pay zones must carry the same day', () => {
  const dir = folder({ ...fresh, zonesJson: '2026-10-01' });
  const report = checkTables({ dir, now: at('2026-10-10') });
  assert.equal(report.problems.length, 1);
  assert.match(report.problems[0], /the two copies of the pay zones disagree/);
  assert.match(report.problems[0], /lib\/pay-zone-table\.ts 2026-10-08/);
  assert.match(report.problems[0], /native\/pay_zone_table\.json 2026-10-01/);
});

test('the report lists each table, and the rebuild only for tables that need it', () => {
  const ok = formatReport(
    checkTables({ dir: folder(fresh), now: at('2026-10-16') }),
  );
  assert.equal(ok[0], 'Shipped tables, checked 2026-10-16 (old after 10 days)');
  assert.equal(ok.length, 5);
  assert.match(
    ok[1],
    /^ {2}lib\/pay-zone-table\.ts +2026-10-08 {2}8 days +OK$/,
  );
  assert.ok(!ok.some((line) => /Rebuild with/.test(line)));
  const old = formatReport(
    checkTables({ dir: folder(fresh), now: at('2026-10-30') }),
  );
  assert.ok(old.includes('Rebuild with:'));
  // The two pay-zone files share one command, which is listed once.
  assert.equal(
    old.filter((line) => /tools\/pay-zone-table\.mjs/.test(line)).length,
    1,
  );
  assert.ok(old.some((line) => /tools\/model-usd-ranges\.mjs/.test(line)));
  assert.ok(old.some((line) => /native\/build_priors\.py/.test(line)));
  assert.ok(old.some((line) => /^Problem: .* is 22 days old/.test(line)));
  const one = formatReport(
    checkTables({
      dir: folder({
        ...fresh,
        zonesTs: '2026-10-15',
        priors: '2026-10-15',
        ranges: '2026-10-15',
      }),
      now: at('2026-10-16'),
    }),
  );
  assert.match(one[1], / 1 day +OK$/);
});

test('the command warns by default and fails only with --strict', () => {
  const dir = folder(fresh);
  const lines = [];
  const log = (line) => lines.push(line);
  assert.equal(run(['--now', '2026-10-16'], { dir, log }), 0);
  assert.equal(run(['--now', '2026-10-16', '--strict'], { dir, log }), 0);
  assert.equal(run(['--now', '2026-10-30'], { dir, log }), 0);
  assert.equal(run(['--now', '2026-10-30', '--strict'], { dir, log }), 1);
  // A longer limit lets the same tables through.
  assert.equal(
    run(['--now', '2026-10-30', '--strict', '--max-days', '30'], { dir, log }),
    0,
  );
  assert.equal(run(['--max-days', 'ten'], { dir, log }), 2);
  assert.equal(run(['--now', 'tomorrow'], { dir, log }), 2);
  assert.ok(lines.some((line) => /OLD$/.test(line)));
});

test('run from the command line it reads this repository and sets the exit code', () => {
  const tool = path.join(repo, 'tools/table-age.mjs');
  const ask = (...args) =>
    spawnSync(process.execPath, [tool, ...args], {
      encoding: 'utf8',
      cwd: os.tmpdir(),
    });
  const far = ask('--strict', '--now', '2099-01-01');
  assert.equal(far.status, 1);
  assert.match(far.stdout, /Shipped tables, checked 2099-01-01/);
  assert.match(far.stdout, /Rebuild with:/);
  // The day the tables were built: everything is 0 days old.
  const built = ask('--strict', '--now', TABLES_BUILT_DAY());
  assert.equal(built.status, 0, built.stdout);
});

/** The newest date among the real tables. */
function TABLES_BUILT_DAY() {
  const days = checkTables({ dir: repo }).rows.map((row) => tableDay(row.date));
  return new Date(Math.max(...days)).toISOString().slice(0, 10);
}

test('the real tables have readable dates and the pay zones agree', () => {
  const report = checkTables({ dir: repo, now: new Date() });
  for (const row of report.rows)
    assert.notEqual(
      row.status,
      'unreadable',
      `${row.file} has no readable date`,
    );
  const zones = report.rows.filter((row) => row.group === 'pay-zones');
  assert.equal(zones.length, 2);
  assert.equal(
    tableDay(zones[0].date),
    tableDay(zones[1].date),
    'lib/pay-zone-table.ts and native/pay_zone_table.json were built on different days',
  );
});
