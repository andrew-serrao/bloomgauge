#!/usr/bin/env node
// How old the shipped pay tables are. Owner tool; never bundled; it changes nothing and reads no
// network. Four files carry numbers that were measured once and ship until someone rebuilds
// them. The app prefers the hosted network view where it has enough data for a Mac's class, so
// these are what a Mac shows when it has too little or cannot reach it:
//
//     lib/pay-zone-table.ts, native/pay_zone_table.json   tools/pay-zone-table.mjs
//     lib/model-usd-ranges.ts                             tools/model-usd-ranges.mjs
//     native/shared-priors.json                           native/build_priors.py
//
//     node tools/table-age.mjs                 # list their dates; says OLD past 10 days; exit 0
//     node tools/table-age.mjs --strict        # exit 1 for an old, unreadable or disagreeing table
//     node tools/table-age.mjs --max-days 14   # a different limit
//
// Rebased, not rebuilt (Oct 26): the ranges and the starting curves could not be rebuilt from the
// site's data after the tiny-request flood stopped, so tools/model-usd-ranges-rescale.mjs and
// tools/shared-priors-rescale.mjs scaled the Oct 20 figures by the measured ratios. Their dates
// stay the poll's (the period label and sources.rescaled say they are scaled); the next real
// weekly rebuild replaces them.
//
// Run it with the release check. Each table is rebuilt weekly by hand from public polls that
// live outside this repository, so the fix for OLD is a rebuild, never an edit of the dates.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DAY_MS = 86400000;
/** A weekly rebuild, plus three days for the poll to land. */
export const DEFAULT_MAX_DAYS = 10;

const fromSource = (pattern) => (text) => pattern.exec(text)?.[1] ?? null;
const fromJson = (key) => (text) => {
  try {
    const value = JSON.parse(text)?.[key];
    return typeof value === 'string' ? value : null;
  } catch {
    return null;
  }
};

const PAY_ZONES =
  'node tools/pay-zone-table.mjs <payzones.json> "<period>" <as-of>';
export const TABLES = [
  {
    file: 'lib/pay-zone-table.ts',
    group: 'pay-zones',
    read: fromSource(/PAY_ZONE_TABLE_AS_OF\s*=\s*'([^']+)'/),
    rebuild: PAY_ZONES,
  },
  {
    file: 'native/pay_zone_table.json',
    group: 'pay-zones',
    read: fromJson('asOf'),
    rebuild: PAY_ZONES,
  },
  {
    file: 'lib/model-usd-ranges.ts',
    group: 'model-usd-ranges',
    read: fromSource(/\bbuilt:\s*'([^']+)'/),
    rebuild:
      'node tools/model-usd-ranges.mjs <model-usd-ranges.json> "<period>"',
  },
  {
    file: 'native/shared-priors.json',
    group: 'shared-priors',
    read: fromJson('builtAt'),
    rebuild:
      'python3 native/build_priors.py <copy of the history database> --out native/shared-priors.json',
  },
];

/** The day (UTC midnight, ms) a table says it was built, or null: "2026-10-08" and
 * "2026-10-08T10:16" both read as Oct 8; anything that is not a real calendar day does not. */
export function tableDay(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:$|T)/.exec(value ?? '');
  if (!match) return null;
  const [year, month, day] = match.slice(1).map(Number);
  const ms = Date.UTC(year, month - 1, day);
  const back = new Date(ms);
  return back.getUTCFullYear() === year &&
    back.getUTCMonth() === month - 1 &&
    back.getUTCDate() === day
    ? ms
    : null;
}

const today = (now) =>
  Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());

/**
 * Each table's date and age in whole days, and what is wrong: `problems` lists a table older
 * than `maxDays`, one with no readable date or a date still to come, and the two copies of
 * the pay zones disagreeing (one tool writes both, so they always carry the same date).
 */
export function checkTables({
  dir = root,
  now = new Date(),
  maxDays = DEFAULT_MAX_DAYS,
} = {}) {
  const rows = TABLES.map((table) => {
    let date = null;
    try {
      date = table.read(fs.readFileSync(path.join(dir, table.file), 'utf8'));
    } catch {
      /* A missing file reads as no date. */
    }
    const day = tableDay(date);
    const age = day == null ? null : Math.round((today(now) - day) / DAY_MS);
    const status =
      day == null
        ? 'unreadable'
        : age < 0
          ? 'future'
          : age > maxDays
            ? 'old'
            : 'ok';
    return { ...table, date, age, status };
  });
  const problems = [];
  for (const row of rows) {
    if (row.status === 'old')
      problems.push(`${row.file} is ${row.age} days old (limit ${maxDays})`);
    else if (row.status === 'unreadable')
      problems.push(`${row.file} has no readable date`);
    else if (row.status === 'future')
      problems.push(
        `${row.file} is dated ${row.date}, which has not happened yet`,
      );
  }
  const zones = rows.filter((row) => row.group === 'pay-zones');
  const zoneDays = new Set(zones.map((row) => tableDay(row.date)));
  if (zoneDays.size > 1)
    problems.push(
      `the two copies of the pay zones disagree: ${zones
        .map((row) => `${row.file} ${row.date}`)
        .join(', ')}`,
    );
  return { rows, problems, maxDays, now };
}

const days = (n) => `${n} ${n === 1 ? 'day' : 'days'}`;

/** The report as lines of text. */
export function formatReport({ rows, problems, maxDays, now }) {
  const width = Math.max(...rows.map((row) => row.file.length));
  const lines = [
    `Shipped tables, checked ${now.toISOString().slice(0, 10)} (old after ${days(maxDays)})`,
  ];
  for (const row of rows) {
    const date = (row.age == null ? 'no date' : row.date.slice(0, 10)).padEnd(
      10,
    );
    const age = row.age == null ? '' : days(row.age);
    lines.push(
      `  ${row.file.padEnd(width)}  ${date}  ${age.padEnd(8)}  ${row.status.toUpperCase()}`,
    );
  }
  const rebuilds = [
    ...new Set(
      rows.filter((row) => row.status !== 'ok').map((row) => row.rebuild),
    ),
  ];
  if (rebuilds.length) {
    lines.push(
      '',
      'Rebuild with:',
      ...rebuilds.map((command) => `  ${command}`),
    );
  }
  if (problems.length) lines.push('', ...problems.map((p) => `Problem: ${p}`));
  return lines;
}

/** The command line. Returns the exit code: 1 only with --strict and a problem. */
export function run(argv, { dir = root, log = console.log } = {}) {
  const strict = argv.includes('--strict');
  const option = (name) => {
    const at = argv.indexOf(name);
    return at === -1 ? undefined : argv[at + 1];
  };
  const limit = option('--max-days');
  const maxDays = limit === undefined ? DEFAULT_MAX_DAYS : Number(limit);
  if (!Number.isInteger(maxDays) || maxDays < 0) {
    log(
      'usage: node tools/table-age.mjs [--strict] [--max-days N] [--now YYYY-MM-DD]',
    );
    return 2;
  }
  const at = option('--now');
  const day = at === undefined ? today(new Date()) : tableDay(at);
  if (day == null) {
    log('--now wants a day like 2026-10-16');
    return 2;
  }
  const report = checkTables({ dir, now: new Date(day), maxDays });
  for (const line of formatReport(report)) log(line);
  return strict && report.problems.length ? 1 : 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  process.exitCode = run(process.argv.slice(2));
