import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  coloursIn,
  coloursInText,
  dailyRefreshError,
  earningsTiers,
  isPartDay,
  PART_DAY_LABEL,
  TIER_MIN_DAYS,
} from './daily-earnings.ts';

test('a failed daily earnings refresh names its HTTP status', () => {
  // 403: the phone's Tailscale trust lapsed; 503: a read failed on the Mac; 502: Serve lost it.
  assert.equal(
    dailyRefreshError(403),
    'Daily earnings could not be refreshed (HTTP 403). Retrying.',
  );
  assert.equal(
    dailyRefreshError(503, false),
    'Daily earnings could not be refreshed (HTTP 503).',
  );
});

// Day 1 (user enablement, Oct 16): BloomGauge starts partway through a day, so the server never
// calls that day complete. The calendar reads it as a part day and counts down to the colours.
test('day 1 is the part day of the recorded history, and nothing else is', () => {
  const start = 1_000_000;
  const day = {
    at: start - 5 * 3600,
    end: start + 19 * 3600,
    status: 'unknown',
  };
  assert.equal(PART_DAY_LABEL, 'Day 1, part day');
  assert.equal(isPartDay(day, start), true);
  // The history began before the day, after it, or the day is already complete or today.
  assert.equal(isPartDay(day, day.at - 1), false);
  assert.equal(isPartDay(day, day.end), false);
  assert.equal(isPartDay({ ...day, status: 'complete' }, start), false);
  assert.equal(isPartDay({ ...day, status: 'today' }, start), false);
  // No recorded history yet, or a bad value, names no part day.
  for (const bad of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY])
    assert.equal(isPartDay(day, bad), false);
  // A later gap day (BloomGauge wasn't running) is still "wasn't running".
  assert.equal(
    isPartDay({ ...day, at: day.end, end: day.end + 86400 }, start),
    false,
  );
});

test('the colours count down from the complete days still missing; day 1 never completes', () => {
  assert.equal(TIER_MIN_DAYS, 7);
  // Day 1: nothing complete, and today is the part day that never completes, so day 9 is
  // the first day with colours: 8 days away.
  assert.equal(coloursIn(0, true), 8);
  // Day 2 to day 8: one more complete day each midnight, 7 down to 1.
  assert.deepEqual(
    [0, 1, 2, 3, 4, 5, 6].map((n) => coloursIn(n, false)),
    [7, 6, 5, 4, 3, 2, 1],
  );
  // Seven complete days exist (a Mac whose days all earned the same still has no scale): no count.
  assert.equal(coloursIn(7, false), 0);
  assert.equal(coloursIn(12, false), 0);
  assert.equal(coloursIn(Number.NaN, false), 7);
  assert.equal(coloursInText(1), 'Colours in 1 day');
  assert.equal(coloursInText(5), 'Colours in 5 days');
  // The count and the scale agree: the day the count reaches 0 is the first day with a scale.
  const complete = (n) =>
    Array.from({ length: n }, (_, i) => ({
      at: 100 + i * 86400,
      usd: i + 1,
      status: 'complete',
    }));
  for (let n = 0; n <= 10; n++)
    assert.equal(
      earningsTiers(complete(n)) === null,
      coloursIn(n, false) > 0,
      `${n} days`,
    );
});

test('the calendar names day 1 a part day and counts down to the colours', () => {
  const daily = readFileSync(
    new URL('../components/dashboard/daily-earnings.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    daily,
    /\{hasPartDay && <span className="unknown">\{PART_DAY_LABEL\}<\/span>\}/,
  );
  assert.match(daily, /\? coloursInText\(colourDays\)/);
  // The count reads the same 30-day reading as the scale, not the chart's own range.
  assert.match(
    daily,
    /const scaleReading =\s+\(saved\?\.key === key \? saved\.outlook : null\) \?\? data/,
  );
  // The old line stays for a Mac with seven complete days and still no spread.
  assert.match(
    daily,
    /`Colours start after \$\{TIER_MIN_DAYS\} complete days`/,
  );
  // Time BloomGauge wasn't running keeps its legend unless the part day is the only hatched day.
  assert.match(daily, /\(!hasPartDay \|\| hasGapDay\)/);
  // The dialog says it too.
  assert.match(daily, /partDay=\{!!explainedDay && partDay\(explainedDay\)\}/);
  const detail = readFileSync(
    new URL('../components/dashboard/day-detail.tsx', import.meta.url),
    'utf8',
  );
  assert.match(detail, /\? PART_DAY_LABEL\s+: statusLabel\[/);
  assert.match(detail, /\? 'Part day'\s+: 'Incomplete record'/);
});
