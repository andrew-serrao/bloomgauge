import assert from 'node:assert/strict';
import test from 'node:test';

const {
  earningsCoverage,
  hasRecovered,
  MIN_MISSING_SECONDS,
  missingCoverage,
  missingTimeLabel,
  partialTotalNote,
  recoveredTotalNote,
} = await import('./earnings-coverage.ts');

const H = 3600;
const now = 1_790_564_400;
const day = { start: now - 24 * H, end: now };

test('the Oct 26 report: quit for 17 of the last 24 hours reads "at least", with the time missing', () => {
  // The app was closed from 10 AM to 3 AM; the Mac kept earning ($2.05 here, $8.07 on the console).
  const gap = { start: now - 18 * H, end: now - 1 * H };
  const coverage = earningsCoverage(day, [gap]);
  assert.equal(coverage.missingSeconds, 17 * H);
  assert.equal(coverage.partial, true);
  assert.equal(
    partialTotalNote(coverage.missingSeconds, 'the last 24 h'),
    'No data for ~17 h of the last 24 h',
  );
});

test('no gaps, or no list at all, is a complete period', () => {
  for (const gaps of [[], undefined, null]) {
    const coverage = earningsCoverage(day, gaps);
    assert.equal(coverage.missingSeconds, 0);
    assert.equal(coverage.partial, false);
  }
});

test('only the part of a gap inside the period counts', () => {
  // Starts before the window and ends 2 h into it; another starts 3 h before the end and runs on.
  const edges = earningsCoverage(day, [
    { start: day.start - 10 * H, end: day.start + 2 * H },
    { start: now - 3 * H, end: now + 5 * H },
  ]);
  assert.equal(edges.missingSeconds, 5 * H);
  // A gap wholly before or after the period is not this period's.
  const outside = earningsCoverage(day, [
    { start: day.start - 9 * H, end: day.start - 1 * H },
    { start: now + H, end: now + 2 * H },
  ]);
  assert.equal(outside.missingSeconds, 0);
  assert.equal(outside.partial, false);
});

test('overlapping and nested gaps count once', () => {
  const coverage = earningsCoverage(day, [
    { start: now - 10 * H, end: now - 6 * H },
    { start: now - 8 * H, end: now - 4 * H },
    { start: now - 9 * H, end: now - 7 * H },
    { start: now - 20 * H, end: now - 19 * H },
  ]);
  // 10 h to 4 h ago is one stretch (6 h), plus the separate hour.
  assert.equal(coverage.missingSeconds, 7 * H);
});

test('a few minutes of lag is not a gap worth a flag; five minutes is', () => {
  const short = earningsCoverage(day, [
    { start: now - 5 * H, end: now - 5 * H + MIN_MISSING_SECONDS - 1 },
  ]);
  assert.equal(short.partial, false);
  const exact = earningsCoverage(day, [
    { start: now - 5 * H, end: now - 5 * H + MIN_MISSING_SECONDS },
  ]);
  assert.equal(exact.partial, true);
  // Small gaps add up: two 3-minute gaps are 6 minutes missing.
  const two = earningsCoverage(day, [
    { start: now - 5 * H, end: now - 5 * H + 180 },
    { start: now - 2 * H, end: now - 2 * H + 180 },
  ]);
  assert.equal(two.missingSeconds, 360);
  assert.equal(two.partial, true);
});

test('malformed gaps are skipped, never turned into missing time', () => {
  const coverage = earningsCoverage(day, [
    null,
    {},
    { start: NaN, end: now },
    { start: now - H, end: Infinity },
    { start: now - 2 * H, end: now - 3 * H },
    { start: 'a', end: 'b' },
  ]);
  assert.equal(coverage.missingSeconds, 0);
  assert.equal(coverage.partial, false);
  const none = {
    missingSeconds: 0,
    partial: false,
    recoveredUsd: 0,
    recoveredSeconds: 0,
  };
  assert.deepEqual(missingCoverage(NaN), none);
  assert.deepEqual(missingCoverage(-5), none);
});

test('the missing time is said the way a person says it', () => {
  assert.equal(missingTimeLabel(300), '5 min');
  assert.equal(missingTimeLabel(35 * 60), '35 min');
  assert.equal(missingTimeLabel(89 * 60), '90 min');
  assert.equal(missingTimeLabel(90 * 60), '2 h');
  assert.equal(missingTimeLabel(17 * H), '17 h');
  assert.equal(missingTimeLabel(35 * H), '35 h');
  assert.equal(missingTimeLabel(36 * H), '1.5 days');
  assert.equal(missingTimeLabel(48 * H), '2 days');
  assert.equal(missingTimeLabel(100 * H), '4 days');
  assert.equal(
    partialTotalNote(2 * H, 'this period'),
    'No data for ~2 h of this period',
  );
});

test('the Oct 26 report with the lifetime amount: nothing is missing, the $6.02 is the gap’s', () => {
  // Same 17 h quit, but the lifetime total says $6.02 was earned in it ($2.05 recorded + $6.02 = $8.07).
  const gap = { start: now - 18 * H, end: now - 1 * H, usd: 6.02 };
  const coverage = earningsCoverage(day, [gap]);
  assert.equal(coverage.missingSeconds, 0);
  assert.equal(coverage.partial, false);
  assert.equal(coverage.recoveredUsd, 6.02);
  assert.equal(coverage.recoveredSeconds, 17 * H);
  assert.equal(hasRecovered(coverage), true);
  assert.equal(
    recoveredTotalNote('$6.02', coverage.recoveredSeconds),
    'Includes $6.02 earned while BloomGauge wasn’t recording (~17 h, not split by hour or model)',
  );
});

test('an amount has no hour: a gap that crosses the period’s edge stays missing time', () => {
  // 30 h to 6 h ago, with $9 earned somewhere inside: a 24 h period holds 18 h of it, and nobody
  // knows how much of the $9 that is.
  const edge = { start: now - 30 * H, end: now - 6 * H, usd: 9 };
  const coverage = earningsCoverage(day, [edge]);
  assert.equal(coverage.recoveredUsd, 0);
  assert.equal(coverage.recoveredSeconds, 0);
  assert.equal(coverage.missingSeconds, 18 * H);
  assert.equal(coverage.partial, true);
  // The same gap wholly inside a longer period is recovered.
  const week = earningsCoverage({ start: now - 168 * H, end: now }, [edge]);
  assert.equal(week.recoveredUsd, 9);
  assert.equal(week.missingSeconds, 0);
});

test('a total filtered to one model takes no amount that belongs to no model', () => {
  const gap = { start: now - 18 * H, end: now - 1 * H, usd: 6.02 };
  const coverage = earningsCoverage(day, [gap], false);
  assert.equal(coverage.recoveredUsd, 0);
  assert.equal(coverage.missingSeconds, 17 * H);
  assert.equal(coverage.partial, true);
});

test('a gap whose amount is unknown or unusable stays missing; a known zero is complete', () => {
  const base = { start: now - 18 * H, end: now - 1 * H };
  for (const usd of [undefined, null, NaN, Infinity, -1, '6']) {
    const coverage = earningsCoverage(day, [{ ...base, usd }]);
    assert.equal(coverage.recoveredUsd, 0, String(usd));
    assert.equal(coverage.missingSeconds, 17 * H, String(usd));
  }
  // Nothing was earned while the app was quit: the period is complete, with nothing to add.
  const zero = earningsCoverage(day, [{ ...base, usd: 0 }]);
  assert.equal(zero.missingSeconds, 0);
  assert.equal(zero.partial, false);
  assert.equal(hasRecovered(zero), false);
});

test('one gap listed twice is recovered once; another gap’s time overlapping it is not counted twice', () => {
  const gap = { start: now - 18 * H, end: now - 10 * H, usd: 3 };
  const twice = earningsCoverage(day, [gap, { ...gap }]);
  assert.equal(twice.recoveredUsd, 3);
  assert.equal(twice.recoveredSeconds, 8 * H);
  // A gap with no amount that overlaps the recovered one: only its other 2 h are missing.
  const mixed = earningsCoverage(day, [
    gap,
    { start: now - 12 * H, end: now - 8 * H },
  ]);
  assert.equal(mixed.recoveredUsd, 3);
  assert.equal(mixed.missingSeconds, 2 * H);
  assert.equal(mixed.partial, true);
});

test('only an amount of a cent or more is worth saying', () => {
  assert.equal(hasRecovered(null), false);
  assert.equal(hasRecovered(undefined), false);
  assert.equal(hasRecovered(missingCoverage(0)), false);
  const gap = (usd) => ({ start: now - 5 * H, end: now - 4 * H, usd });
  assert.equal(hasRecovered(earningsCoverage(day, [gap(0.004)])), false);
  assert.equal(hasRecovered(earningsCoverage(day, [gap(0.005)])), true);
});
