import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  EARN_MORE_EARNING_DAYS,
  earnMoreCopy,
  shouldShowEarnMore,
  validEarnMoreStatus,
} from './earn-more.ts';

const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const open = {
  schema: 1,
  available: true,
  earningDays: 1,
  waiting: false,
  closed: false,
};

test('the card, in BK Onboarding’s words: after one earning day, Turn on or Not now', () => {
  assert.equal(EARN_MORE_EARNING_DAYS, 1);
  assert.equal(earnMoreCopy.title, 'Earn more on this Mac?');
  assert.equal(
    earnMoreCopy.body,
    'BloomGauge can keep the best-paying model loaded and restart Darkbloom if it stops.',
  );
  assert.equal(earnMoreCopy.turnOn, 'Turn on');
  assert.equal(earnMoreCopy.notNow, 'Not now');
  // Turn on confirms the restart first.
  assert.match(earnMoreCopy.confirm, /restart/);
  const tsx = read('components/dashboard/earn-more.tsx');
  assert.match(tsx, /onClick=\{\(\) => setConfirming\(true\)\}/);
  assert.match(tsx, /confirming \? \(/);
  assert.match(tsx, /onClick=\{\(\) => void close\('turn-on'\)\}/);
  assert.match(tsx, /'X-Bloom-Action': 'earn-more'/);
  // One at a time with the other one-time cards; nothing in a browser without the Mac.
  assert.match(tsx, /useOneTimeTurn\('earn-more', wanted\)/);
  // On Overview, below Earnings and Pulse, ahead of the star card.
  const page = read('app/page.tsx');
  assert.ok(page.indexOf('<EarnMoreCard') > page.indexOf('<EarningsLayout'));
  assert.ok(page.indexOf('<EarnMoreCard') < page.indexOf('<StarPrompt'));
});

test('shows only when the Mac says so and nothing needs attention', () => {
  assert.equal(shouldShowEarnMore({ status: open, otherCards: 0 }), true);
  assert.equal(shouldShowEarnMore({ status: null, otherCards: 0 }), false);
  for (const change of [
    { available: false },
    { closed: true },
    { waiting: true },
    { earningDays: 0 },
  ])
    assert.equal(
      shouldShowEarnMore({ status: { ...open, ...change }, otherCards: 0 }),
      false,
      JSON.stringify(change),
    );
  assert.equal(shouldShowEarnMore({ status: open, otherCards: 1 }), false);
});

test('the Mac’s answer is checked before it is shown', () => {
  assert.equal(validEarnMoreStatus(open), true);
  for (const bad of [
    null,
    [],
    { ...open, schema: 2 },
    { ...open, earningDays: 2 },
    { ...open, earningDays: -1 },
    { ...open, waiting: 'no' },
    { ...open, closed: undefined },
  ])
    assert.equal(validEarnMoreStatus(bad), false);
});
