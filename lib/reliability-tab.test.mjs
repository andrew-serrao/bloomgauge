// Beta 55, Andrew Oct 6: the Target report is gone. Its slot was a Reliability tab for a day;
// the card is now on Overview again ("no point in putting it in its own tab"; 1.62, Andrew's
// pick: under Your Macs on a Mac, last on a phone), and the old `target` and `reliability` ids
// (links, saved sessions, notifications) open Overview at that card (beta 56's
// `screen#section`, TRIM-UI `overview#reliability`).
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const exists = (file) => fs.existsSync(new URL(file, import.meta.url));
const { legacyScreen, legacyScreens } = await import('./legacy-screens.ts');

test('the Target screen, its endpoint and its collector code are gone', () => {
  for (const file of [
    '../components/dashboard/earnings-target.tsx',
    './earnings-target.ts',
    '../native/earnings_target.py',
    '../native/test_earnings_target.py',
    '../native/test_earnings_target.mjs',
  ])
    assert.ok(!exists(file), `${file} should be removed`);
  const collector = read('../native/collector.py');
  assert.doesNotMatch(collector, /earnings-target|earnings_target/);
  assert.doesNotMatch(
    read('../native/bundle-resources.txt'),
    /earnings_target/,
  );
  assert.doesNotMatch(read('../app/globals.css'), /earnings-target|\.target-/);
  assert.doesNotMatch(read('../app/page.tsx'), /EarningsTarget|name="target"/);
  // The Good/Great day bands and the end-of-day chip are Your earning days', not Target's.
  assert.ok(exists('./daily-earnings.ts'));
  assert.match(read('../app/page.tsx'), /DailyEarningsPanel/);
});

test('Reliability is the last card on Overview, not a tab (Andrew, Oct 6: "no point in putting it in its own tab")', () => {
  const nav = read('../components/dashboard/app-navigation.tsx');
  assert.match(
    nav,
    /\['overview', 'Overview'\],\s*\['charts', 'Earnings detail'\],\s*\['machines', 'All Macs'\],\s*\],/,
  );
  assert.doesNotMatch(nav, /'reliability'|'target'/);
  assert.ok(!exists('../components/dashboard/reliability-screen.tsx'));
  const page = read('../app/page.tsx');
  assert.doesNotMatch(page, /<AppScreen name="reliability">|ReliabilityScreen/);
  // On Overview after the cards, before Add another Mac, as before beta 55; only in builds
  // that record it (the Guardian part), nothing in the others.
  const overview = page.slice(page.indexOf('<AppScreen name="overview">'));
  const grid = overview.indexOf('<EarningsLayout');
  const card = overview.indexOf('<GuardianReliability paused={paused} />');
  const addMac = overview.indexOf('<AddAnotherMacCard');
  assert.ok(grid > 0 && grid < card && card < addMac);
  assert.ok(card < overview.indexOf('</AppScreen>'));
});

test('Why not earning? keeps the checklist, with its own Reliability card below and no link to it', () => {
  const page = read('../app/page.tsx');
  const whyScreen = page.slice(page.indexOf('<AppScreen name="why">'));
  assert.doesNotMatch(
    whyScreen.slice(0, whyScreen.indexOf('</AppScreen>')),
    /GuardianReliability/,
  );
  const why = read('../components/dashboard/guardian-why.tsx');
  // My Macs' card keeps its id, so overview#overview-reliability still lands on it.
  assert.match(why, /id=\{details \? 'overview-reliability' : undefined\}/);
  // reveal() keeps a pushed-down card in view for a few seconds, until the person scrolls.
  assert.match(why, /if \(top > window\.innerHeight \/ 2\) element\.scrollIntoView\(\{ block: 'start' \}\);/);
  assert.match(why, /if \(touched \|\| checks >= 12\) return done\(\);/);
  // Pass 3 (spec §4): no "See Reliability" link; the screen's own card is right below.
  assert.doesNotMatch(why, /See Reliability/);
  assert.match(why, /<ReliabilityCard view=\{view\} details=\{false\} \/>/);
  assert.match(
    read('./guide-content.ts'),
    /Reliability, last on Overview in Full view, shows/,
  );
  assert.match(why, /className="panel guardian-card"/);
  // Redesign pass 2: plain kit titles, no eyebrows.
  assert.doesNotMatch(why, /className="eyebrow">(THIS MAC|RELIABILITY)/);
  assert.match(why, /className="std-card-title">\s*Reliability\s*</);
});

test('the old target and reliability ids open My Macs at the Reliability card from every entry point', () => {
  assert.equal(legacyScreen('target'), 'overview#overview-reliability');
  assert.equal(legacyScreen('reliability'), 'overview#overview-reliability');
  assert.equal(
    legacyScreen('overview#overview-reliability'),
    'overview#overview-reliability',
  );
  assert.equal(legacyScreen('overview'), 'overview');
  assert.equal(legacyScreen('nonsense'), 'nonsense');
  assert.equal(legacyScreen(null), null);
  assert.equal(legacyScreen('constructor'), 'constructor');
  // The full map is legacy-screens.test; these two land on the card itself (TRIM-UI).
  assert.equal(legacyScreens.target, 'overview#overview-reliability');
  assert.equal(legacyScreens.reliability, 'overview#overview-reliability');
  const nav = read('../components/dashboard/app-navigation.tsx');
  // ?screen=, the saved screen and navigate() all pass through the map.
  assert.match(
    nav,
    /resolveTarget\(\s*new URLSearchParams\(window\.location\.search\)\.get\('screen'\),?\s*\)/,
  );
  assert.match(
    nav,
    /resolveTarget\(sessionStorage\.getItem\('bloom-screen'\)\)/,
  );
  assert.match(nav, /const target = resolveTarget\(requested\)/);
  assert.match(nav, /const moved = legacyScreen\(target\);/);
});

test('a link to the Reliability card scrolls to it on Overview', () => {
  const page = read('../app/page.tsx');
  // The card's id, asked for by any entry point, is looked for on the home once its reading
  // arrives (seconds on a phone), never after the person scrolls.
  assert.match(page, /useRequestedSection\('overview-reliability'\)/);
  assert.match(page, /document\.getElementById\('overview-reliability'\)/);
  assert.doesNotMatch(page, /PhoneGlance|PHONE_GLANCE|fullOverview/);
  // Notifications (Mac and phone push) and the menu bar never send a Reliability or Target
  // screen id; their allow-lists are Overview, Now and Demand.
  const relay = read('../native/NotificationRelay.swift');
  assert.match(relay, /let bloomNotificationScreens=\["overview","now","demand"\]/);
  assert.match(read('../public/push-sw.js'), /const SCREENS = \['overview', 'now', 'demand'\];/);
  assert.match(read('../native/web_push.py'), /SCREENS = \('overview', 'now', 'demand'\)/);
  const swift = read('../native/App.swift');
  assert.doesNotMatch(swift, /openScreen\("(reliability|target)"/);
});

test('feature counts: a new name for the new screen, the old one gone', () => {
  const events = read('./feature-events.ts');
  assert.match(events, /reliability: 'screen\.earnings\.reliability'/);
  assert.doesNotMatch(events, /screen\.earnings\.target/);
  const counts = read('../native/feature_counts.py');
  assert.match(counts, /'screen\.earnings\.reliability'/);
  assert.doesNotMatch(counts, /screen\.earnings\.target/);
});

test('no user text points at the Target tab any more', () => {
  for (const file of [
    './guide-content.ts',
    '../components/dashboard/demand-auto.tsx',
    '../components/dashboard/guardian-why.tsx',
  ])
    assert.doesNotMatch(read(file), /Earnings → Target|Target report/, file);
});
