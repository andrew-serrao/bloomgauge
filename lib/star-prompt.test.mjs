import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import {
  STAR_USED_DAYS,
  readLocalStarChoice,
  shouldShowStarPrompt,
  starPromptText,
  validStarPromptStatus,
  writeLocalStarChoice,
} from './star-prompt.ts';
import {
  overviewCardsShowing,
  showOverviewCard,
  subscribeOverviewCards,
} from './overview-cards.ts';

const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const status = (overrides = {}) => ({
  schema: 1,
  available: true,
  setupComplete: true,
  daysUsed: STAR_USED_DAYS,
  waiting: false,
  closed: false,
  ...overrides,
});
const ready = (overrides = {}) => ({
  status: status(),
  closedHere: false,
  earning: true,
  otherCards: 0,
  problemPrompt: false,
  ...overrides,
});

test('shows once BloomGauge has been in use for 7 whole days, not before', () => {
  assert.equal(STAR_USED_DAYS, 7);
  assert.equal(shouldShowStarPrompt(ready()), true);
  for (const daysUsed of [0, 1, 3, 6])
    assert.equal(
      shouldShowStarPrompt(ready({ status: status({ daysUsed }) })),
      false,
      `${daysUsed} days`,
    );
});

test('a click or a dismissal means never again, on any device', () => {
  // Closed on the Mac or the phone: the Mac's record hides it everywhere.
  assert.equal(
    shouldShowStarPrompt(ready({ status: status({ closed: true }) })),
    false,
  );
  // Closed in this browser, even if the Mac didn't get it yet.
  assert.equal(shouldShowStarPrompt(ready({ closedHere: true })), false);
  for (const action of ['star', 'dismiss'])
    for (const saved of [true, false])
      assert.deepEqual(
        readLocalStarChoice(writeLocalStarChoice({ action, saved })),
        { action, saved },
      );
  for (const raw of [
    null,
    '',
    '{',
    '[]',
    '"star"',
    '{"action":"open","saved":true}',
    '{"action":"star"}',
    '{"action":"star","saved":"yes"}',
  ])
    assert.equal(readLocalStarChoice(raw), null, String(raw));
});

test('never during setup, while a problem banner or setup card shows, or while not earning', () => {
  assert.equal(
    shouldShowStarPrompt(ready({ status: status({ setupComplete: false }) })),
    false,
  );
  assert.equal(shouldShowStarPrompt(ready({ otherCards: 1 })), false);
  assert.equal(shouldShowStarPrompt(ready({ otherCards: 3 })), false);
  assert.equal(shouldShowStarPrompt(ready({ problemPrompt: true })), false);
  assert.equal(shouldShowStarPrompt(ready({ earning: false })), false);
  // Unknown (loading, unreachable, unreadable) or setup preview: stays away.
  assert.equal(shouldShowStarPrompt(ready({ status: null })), false);
  assert.equal(
    shouldShowStarPrompt(
      ready({
        status: status({
          available: false,
          setupComplete: false,
          daysUsed: 0,
          closed: true,
        }),
      }),
    ),
    false,
  );
});

test('waits its turn when the Mac says so (one card a day, in a fixed order)', () => {
  // Behind the anonymous usage data ask (native/one_time_cards.py) while that can still show.
  assert.equal(
    shouldShowStarPrompt(ready({ status: status({ waiting: true }) })),
    false,
  );
  assert.equal(validStarPromptStatus(status({ waiting: true })), true);
});

test('only a well-formed reply from the Mac counts', () => {
  assert.equal(validStarPromptStatus(status()), true);
  assert.equal(validStarPromptStatus(status({ daysUsed: 0 })), true);
  for (const bad of [
    null,
    [],
    'yes',
    status({ schema: 2 }),
    status({ available: 'true' }),
    status({ setupComplete: 1 }),
    status({ closed: null }),
    status({ waiting: undefined }),
    status({ waiting: 'no' }),
    status({ daysUsed: -1 }),
    status({ daysUsed: 8 }),
    status({ daysUsed: 6.5 }),
    status({ daysUsed: '7' }),
  ])
    assert.equal(validStarPromptStatus(bad), false, JSON.stringify(bad));
});

test('attention cards on Overview are counted while they show', () => {
  let changes = 0;
  const stop = subscribeOverviewCards(() => changes++);
  assert.equal(overviewCardsShowing(), 0);
  const outage = showOverviewCard('network-outage');
  const discovery = showOverviewCard('feature-discovery');
  const again = showOverviewCard('feature-discovery'); // a second copy of the same card
  assert.equal(overviewCardsShowing(), 2);
  discovery();
  discovery(); // undoing twice changes nothing
  assert.equal(overviewCardsShowing(), 2);
  again();
  outage();
  assert.equal(overviewCardsShowing(), 0);
  stop();
  showOverviewCard('usage-invitation')();
  assert.equal(changes, 6);
});

test("the card and its wiring: quiet, Andrew's words, no counts or pop-ups", () => {
  // Andrew's copy, verbatim (Oct 5).
  assert.deepEqual(starPromptText, {
    title: 'Enjoying BloomGauge?',
    body: "Hi, I'm Andrew, the developer. If BloomGauge has been useful this week, a star on GitHub helps me out a lot and helps other providers find it. Thanks!",
    star: 'Star on GitHub',
    notNow: 'Not now',
  });
  const card = read('components/dashboard/star-prompt.tsx');
  assert.match(card, /href=\{bloomGitHubRepo\}/);
  assert.match(card, /target="_blank"/);
  assert.match(card, /rel="noopener noreferrer"/);
  assert.match(card, /referrerPolicy="no-referrer"/);
  assert.match(
    card,
    /<strong>\{starPromptText\.title\}<\/strong> \{starPromptText\.body\}/,
  );
  assert.match(card, /\{starPromptText\.star\} <span/);
  assert.match(card, />\s*\{starPromptText\.notNow\}\s*</);
  // The same repo link as About's "Star on GitHub".
  assert.match(
    read('components/dashboard/about-bloom.tsx'),
    /href=\{bloomGitHubRepo\}/,
  );
  assert.match(card, /'X-Bloom-Action': 'star-prompt'/);
  assert.match(card, /fetch\('\/api\/star-prompt'/);
  // No notification, pop-up, dialog, or stars fetched from GitHub.
  assert.doesNotMatch(
    card,
    /Notification|window\.open|alert\(|confirm\(|<dialog|api\.github|stargazers/,
  );
  // Last on Overview, after Earn more, with the same "earning" readings as the usage data ask.
  // 1.62 polish: the 2-hour suggestion card (FeatureDiscovery) is gone; Earn more is the one
  // Manager pitch.
  const page = read('app/page.tsx');
  assert.match(
    page,
    /<EarnMoreCard[\s\S]*?\/>\s*<StarPrompt\s+active=\{navigation\.screen === 'overview' && !paused\}\s+earning=\{earning\}\s*\/>\s*<\/AppScreen>/,
  );
  assert.doesNotMatch(page, /FeatureDiscovery/);
  // Every problem or setup card on Overview says when it shows.
  for (const [file, id] of [
    ['components/dashboard/network-outage.tsx', 'network-outage'],
    ['components/dashboard/usage-sharing.tsx', 'usage-invitation'],
  ])
    assert.match(read(file), new RegExp(`useOverviewCard\\('${id}', `), file);
  // Guardian's "See why" line, in builds that have it (private for now).
  if (
    existsSync(
      new URL('../components/dashboard/guardian-why.tsx', import.meta.url),
    )
  )
    assert.match(
      read('components/dashboard/guardian-why.tsx'),
      /useOverviewCard\('guardian-callout', !!callout\)/,
    );
  // Starring from About closes the card too.
  assert.match(
    read('components/dashboard/about-bloom.tsx'),
    /onClick=\{\(\) => void saveStarChoice\('star'\)\}/,
  );
});
