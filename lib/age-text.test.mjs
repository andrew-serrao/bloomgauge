import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ageText } from './age-text.ts';

const now = 1_790_000_000;
const MIN = 60,
  H = 3600,
  DAY = 86400;

test('a reading’s age moves to minutes, hours and days (UI review: "Saved reading · 2844m ago")', () => {
  assert.equal(ageText(null, now), 'Not received');
  assert.equal(ageText(undefined, now), 'Not received');
  assert.equal(ageText(Number.NaN, now), 'Not received');
  assert.equal(ageText(now, now), 'Just now');
  assert.equal(ageText(now - 9, now), 'Just now');
  // A Mac clock a little ahead of the device: not "-3s ago".
  assert.equal(ageText(now + 3, now), 'Just now');
  assert.equal(ageText(now - 15, now), '15s ago');
  assert.equal(ageText(now - 119, now), '119s ago');
  assert.equal(ageText(now - 2 * MIN, now), '2 min ago');
  assert.equal(ageText(now - 47 * MIN - 30, now), '47 min ago');
  assert.equal(ageText(now - 59 * MIN - 59, now), '59 min ago');
  assert.equal(ageText(now - H, now), '1 h ago');
  assert.equal(ageText(now - 2 * H - 50 * MIN, now), '2 h ago');
  // The review's reading: 2844 minutes is 47 hours, not "2844m".
  assert.equal(ageText(now - 2844 * MIN, now), '47 h ago');
  assert.equal(ageText(now - 48 * H, now), '2 days ago');
  assert.equal(ageText(now - 3 * DAY - 5 * H, now), '3 days ago');
  assert.equal(ageText(now - 40 * DAY, now), '40 days ago');
  // No minute-only form is left.
  for (const s of [130, 3599, 2844 * MIN, 9 * DAY])
    assert.doesNotMatch(ageText(now - s, now), /\dm ago/);
});

test('the dashboard’s age() is this one helper', () => {
  const shared = readFileSync(
    new URL('../components/dashboard/shared.tsx', import.meta.url),
    'utf8',
  );
  assert.match(shared, /import \{ ageText \} from '@\/lib\/age-text';/);
  assert.match(
    shared,
    /export const age = \(at: number \| null \| undefined, now = Date\.now\(\) \/ 1000\) =>\s*ageText\(at, now\);/,
  );
  assert.doesNotMatch(shared, /m ago`/);
});
