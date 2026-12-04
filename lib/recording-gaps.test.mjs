import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// Slack, Oct 1: a tester asked whether the app must stay open to keep updating. BloomGauge
// keeps running in the menu bar with its window closed; charts that mark time it wasn't
// running now say so plainly.
const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('charts name time BloomGauge wasn’t running plainly', () => {
  const shared = read('../components/dashboard/shared.tsx');
  assert.match(
    shared,
    /Gaps mean BloomGauge wasn’t running, or the Mac was asleep\./,
  );
  assert.doesNotMatch(shared, /the app was not collecting/);

  const daily = read('../components/dashboard/daily-earnings.tsx');
  assert.match(
    daily,
    /unknown: 'Not fully recorded: BloomGauge wasn’t running'/,
  );
  assert.match(
    daily,
    /<span className="unknown">BloomGauge wasn’t running<\/span>/,
  );
  assert.match(daily, /Earnings from that time may be missing, not zero\./);

  assert.doesNotMatch(daily, /Missing coverage is not zero earnings/);
  // The day detail already says it this way.
  assert.match(read('./day-detail.ts'), /'BloomGauge wasn’t running'/);
});

test('no copy says recording needs the window open', () => {
  const page = read('../app/page.tsx');
  assert.match(
    page,
    /BloomGauge keeps recording with its\s+window\s+closed, until you quit it\./,
  );
  assert.doesNotMatch(page, /recorded while it is open/);
});
