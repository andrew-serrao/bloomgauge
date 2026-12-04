import test from 'node:test';
import assert from 'node:assert/strict';
import { durationText } from './duration-text.ts';
import { duration as healthDuration } from './network-health.ts';
import { duration as dayDuration } from './day-detail.ts';
import { duration as managerDuration } from './optimizer-manager.ts';
import { minutesText } from './switch-rules.ts';
import { agoText } from './guardian-why.ts';
import { ageText } from './age-text.ts';
import { eventAge } from './autopilot.ts';

test('125 minutes reads "2 h 5 min" on every screen', () => {
  assert.equal(durationText(125), '2 h 5 min');
  assert.equal(healthDuration(125 * 60), '2 h 5 min');
  assert.equal(dayDuration(125 / 60), '2 h 5 min');
  assert.equal(managerDuration(125 * 60), '2 h 5 min');
  assert.equal(minutesText(125), '2 h 5 min');
  assert.equal(durationText(3000), '2 d 2 h');
  assert.equal(minutesText(3000), '2 d 2 h');
});

test('one age style: the same seconds read the same everywhere', () => {
  const now = 1_000_000;
  for (const s of [0, 5, 45, 100, 700, 3570, 7300, 200_000]) {
    const want = ageText(now - s, now);
    const lower = want.replace(/^Just now$/, 'just now');
    assert.equal(agoText(now - s, now), lower, `${s}s`);
    assert.equal(eventAge(now - s, now), lower, `${s}s`);
  }
});
