import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  shouldShowWhatsChanged,
  validWhatsChangedStatus,
  readLocalSeen,
  markLocalSeen,
  whatsChangedId,
  earlierChangedId,
  keepEarningScope,
  manualChanges,
  rulesOffChanges,
  modesChanges,
  controlChanges,
  paidBuildChanges,
  fewerStuckChanges,
  heldSwitchChanges,
  managerUseChanges,
  sandboxPayChanges,
  oneManagerChanges,
  cacheWaitChanges,
  recommendedChanges,
  sharedPayChanges,
  expectedPayChanges,
  turnOnChanges,
  fleetChanges,
  payDemandChanges,
  newHomeChanges,
  tourChanges,
  steadyPulseChanges,
  previousChangedIds,
  previousNotes,
  privacyHeading,
  showEarlierChanges,
  showPreviousChanges,
  whatsChangedSections,
  earlierUseKeys,
  changedSince,
  newSinceSetup,
} from './whats-changed.ts';
import * as whatsChanged from './whats-changed.ts';
import { introSeenKey } from './optimizer-intro.ts';
import { releaseSeenKey } from './release-notes.ts';

const server = (returning, seen = []) => ({ available: true, returning, seen });
/** The one section of earlier cards' privacy lines, for these card ids (newest first). */
const privacy = (...ids) => ({
  heading: privacyHeading,
  items: ids.flatMap((id) => previousNotes[id]),
});
/** 1.61's card: the newest of the earlier ones now that the tour has its own. */
const CONTROL_ID = 'control-analysis-2026-10';
/** 1.65's privacy line: the detailed usage news, now carried after 1.65.9's card. */
const USAGE_65 = expectedPayChanges.items[4];
/** 1.63's privacy line: the pay summary news, now carried after 1.65.9's card. */
const PAY_63 = payDemandChanges.items[4];
/** 1.64's privacy line: the first-token times news, now carried after 1.65.9's card. */
const FLEET_64 = fleetChanges.items[4];
/** 1.65.2's privacy line: detailed usage data covers the week before, now carried after 1.65.9's card. */
const USAGE_652 = recommendedChanges.items[3];
/** 1.65.5's privacy line: the Manager move grade, now carried after 1.65.9's card. */
const GRADE_655 = sandboxPayChanges.items[2];
/** 1.65.6's privacy line: Manager-use minutes, now carried after 1.65.9's card. */
const USE_656 = managerUseChanges.items[1];
const USAGE_52 =
  'Anonymous usage data now also improves BloomGauge’s estimates. It’s one switch, in More → Settings.';
const USAGE_55 =
  'Anonymous usage data now includes daily reliability counts (how often this Mac was online, able to serve, and serving, per model). One switch, in More → Settings.';
const PRIVACY_56 =
  'Privacy switches are now in one place: More → Settings → Privacy. The Stay in touch box is gone; to reach us, ask in Slack.';
const offline = { available: false, returning: null, seen: [] };

test('an upgraded Mac sees the card once, on any device', () => {
  const base = { localSeen: [], earlierUseHere: false };
  assert.equal(shouldShowWhatsChanged({ ...base, server: server(true) }), true);
  // Closed on the phone: the Mac's record wins even in a fresh browser.
  assert.equal(
    shouldShowWhatsChanged({ ...base, server: server(true, [whatsChangedId]) }),
    false,
  );
  // Closed in this browser but the Mac could not save it.
  assert.equal(
    shouldShowWhatsChanged({
      server: server(true),
      localSeen: [whatsChangedId],
      earlierUseHere: true,
    }),
    false,
  );
  // A later note gets its own id.
  assert.equal(
    shouldShowWhatsChanged({
      ...base,
      id: 'next-note',
      server: server(true, [whatsChangedId]),
    }),
    true,
  );
});

test('brand-new installs skip it; the first-On explainer covers the manager', () => {
  assert.equal(
    shouldShowWhatsChanged({
      server: server(false),
      localSeen: [],
      earlierUseHere: true,
    }),
    false,
  );
});

test('without the Mac, only a browser an earlier version used shows it', () => {
  for (const s of [null, offline]) {
    assert.equal(
      shouldShowWhatsChanged({
        server: s,
        localSeen: [],
        earlierUseHere: true,
      }),
      true,
    );
    assert.equal(
      shouldShowWhatsChanged({
        server: s,
        localSeen: [],
        earlierUseHere: false,
      }),
      false,
    );
  }
  assert.deepEqual(earlierUseKeys, [releaseSeenKey, introSeenKey]);
});

test('status and local seen lists are read defensively', () => {
  assert.equal(validWhatsChangedStatus(server(true)), true);
  assert.equal(validWhatsChangedStatus(offline), true);
  assert.equal(
    validWhatsChangedStatus({ ...server(true), seen: ['A B'] }),
    false,
  );
  assert.equal(validWhatsChangedStatus({ available: true, seen: [] }), false);
  assert.equal(validWhatsChangedStatus(null), false);
  assert.deepEqual(readLocalSeen('not json'), []);
  assert.deepEqual(readLocalSeen('{"a":1}'), []);
  assert.deepEqual(readLocalSeen(null), []);
  const once = markLocalSeen(null, whatsChangedId);
  assert.deepEqual(readLocalSeen(markLocalSeen(once, whatsChangedId)), [
    whatsChangedId,
  ]);
});

test('beta 52: a new id, one short section, and the earlier card only for Macs that missed it', () => {
  // Beta 52's id, now one of the cards before the newest (Review C10: each card gets its
  // own id).
  const previousChangedId = 'switch-rules-2026-10';
  assert.ok(previousChangedIds.includes(previousChangedId));
  assert.equal(earlierChangedId, 'keep-earning-2026-10');
  assert.equal(
    validWhatsChangedStatus(server(true, [whatsChangedId, earlierChangedId])),
    true,
  );
  // Oct 8 copy cut: beta 52's card keeps only its usage-data line, word for word.
  assert.deepEqual(previousNotes[previousChangedId], [USAGE_52]);
  // Most Macs closed the beta 47–48 card: they see the newest section alone.
  for (const scope of ['manager', 'manual', null])
    assert.deepEqual(whatsChangedSections(scope, true), [
      paidBuildChanges,
    ]);
  // A Mac that never closed it (updated straight from before beta 47): with the Manager off,
  // what Keep this Mac earning does (Guardian's notice points here); with it on, old news.
  assert.deepEqual(whatsChangedSections('manager', true, true), [
    paidBuildChanges,
  ]);
  assert.deepEqual(whatsChangedSections('manual', false, true), [
    paidBuildChanges,
    manualChanges,
  ]);
  assert.equal(showEarlierChanges(server(true), []), true);
  assert.equal(showEarlierChanges(server(true, [earlierChangedId]), []), false);
  assert.equal(showEarlierChanges(server(true), [earlierChangedId]), false);
  assert.equal(showEarlierChanges(server(false), []), false); // a new install
  assert.equal(showEarlierChanges(offline, []), false);
  assert.equal(showEarlierChanges(null, []), false);
  // Closing a card that showed both closes both (Guardian's notice reads the earlier id).
  const card = readFileSync(
    new URL('../components/dashboard/whats-changed.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    card,
    /\.\.\.\(earlier \? \[earlierChangedId\] : \[\]\),\s+\.\.\.previous,\s+whatsChangedId,/,
  );
  assert.match(
    card,
    /whatsChangedSections\(scope, GuardianWhy !== null, earlier, previous\)/,
  );
});

test('beta 53: a new install gets the card from its first update, without what it was set up with', () => {
  // whats_changed.py: `returning` turns true once the Mac runs a newer version than the one
  // it finished setup on (`setupVersion`).
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (returning, setupVersion, seen = []) => ({
    ...server(returning, seen),
    setupVersion,
  });
  // Day one on version N: no card.
  assert.equal(
    shouldShowWhatsChanged({ ...base, server: mac(false, '1.36.72') }),
    false,
  );
  // The same Mac after updating to N+1, or skipping ahead: the card, without the notes of
  // what it was set up with. Set up on beta 53 (1.36.72): beta 56's and 55's sections. Set
  // up on beta 52 (1.36.71): beta 53's too. Earlier: beta 52's as well.
  // Set up on beta 53 itself (1.36.72): beta 53's card isn't news to it.
  assert.equal(changedSince['quiet-models-2026-10'], '1.36.72');
  // Beta 57 (1.36.76), 56 (1.36.75) and 55 (1.36.74) shipped after it: news to this Mac.
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.72'), []), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    'simpler-layout-2026-10',
    'lighter-dashboard-2026-10',
  ]);
  for (const setupVersion of ['1.36.72', '1.36.71', '1.36.64', '1.36.70']) {
    const updated = mac(true, setupVersion);
    const previous = [
      'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', // 1.61.2: likewise
      CONTROL_ID,
      'models-modes-2026-10', // 1.59.0: news to every Mac set up before it
      'rules-off-2026-10', // 1.58.0: likewise
      'steady-pulse-2026-10', // shipped in 1.36.76: likewise
      'simpler-layout-2026-10', // shipped in 1.36.75: likewise
      'lighter-dashboard-2026-10', // shipped in 1.36.74: likewise
      ...(setupVersion < '1.36.72' ? ['quiet-models-2026-10'] : []),
      ...(setupVersion < '1.36.71' ? ['switch-rules-2026-10'] : []),
    ];
    assert.equal(shouldShowWhatsChanged({ ...base, server: updated }), true);
    assert.equal(showEarlierChanges(updated, []), false);
    assert.deepEqual(showPreviousChanges(updated, []), previous, setupVersion);
    assert.deepEqual(
      whatsChangedSections(
        'manual',
        true,
        showEarlierChanges(updated, []),
        showPreviousChanges(updated, []),
      ),
      [paidBuildChanges, privacy(...previous)],
    );
  }
  // Set up before the earlier card shipped (1.36.64): that card's sections are news too.
  // By number: 1.36.9 is older than 1.36.64.
  for (const setupVersion of ['1.36.63', '1.36.9'])
    assert.equal(showEarlierChanges(mac(true, setupVersion), []), true);
  // Old installs (no setup version) are unchanged.
  assert.equal(showEarlierChanges(mac(true, null), []), true);
  assert.equal(showEarlierChanges(server(true), []), true);
  assert.equal(shouldShowWhatsChanged({ ...base, server: server(true) }), true);
  // A card isn't news to a Mac set up on the version that shipped it or a later one.
  assert.equal(newSinceSetup(earlierChangedId, '1.36.64'), false);
  assert.equal(newSinceSetup(earlierChangedId, '1.37.0'), false);
  assert.equal(newSinceSetup(earlierChangedId, '1.36.63'), true);
  assert.equal(newSinceSetup(earlierChangedId, null), true);
  assert.equal(newSinceSetup(earlierChangedId, undefined), true);
  assert.equal(
    shouldShowWhatsChanged({
      ...base,
      id: earlierChangedId,
      server: mac(true, '1.36.66'),
    }),
    false,
  );
  // A card without a known release version shows (this one until release prep adds it).
  assert.equal(newSinceSetup('next-note', '9.9.9'), true);
  // The earlier card always has its version, so the next bump can't skip it by accident.
  assert.equal(changedSince[earlierChangedId], '1.36.64');
  for (const version of Object.values(changedSince))
    assert.match(version, /^\d{1,3}\.\d{1,3}\.\d{1,4}$/);
});

test('beta 53: its own card, then beta 52’s for a Mac that skipped it or never closed it', () => {
  // Beta 53's card has its own id, now the newest of the earlier cards (Review C10).
  const quietModelsId = 'quiet-models-2026-10';
  const previousChangedId = 'switch-rules-2026-10';
  const lighterId = 'lighter-dashboard-2026-10';
  const simplerId = 'simpler-layout-2026-10';
  assert.deepEqual(previousChangedIds, [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    simplerId,
    lighterId,
    quietModelsId,
    previousChangedId,
  ]);
  // Beta 53's card had no privacy news: nothing of it is left (Oct 8 copy cut).
  assert.deepEqual(previousNotes[quietModelsId], []);
  assert.deepEqual(previousNotes[previousChangedId], [USAGE_52]);
  assert.notEqual(whatsChangedId, quietModelsId);
  assert.notEqual(whatsChangedId, previousChangedId);
  assert.notEqual(whatsChangedId, earlierChangedId);
  // Beta 52 shipped as 1.36.71: a Mac set up on it or later had Switch rules from the start.
  assert.equal(changedSince[previousChangedId], '1.36.71');
  assert.equal(newSinceSetup(previousChangedId, '1.36.71'), false);
  assert.equal(newSinceSetup(previousChangedId, '1.36.70'), true);
  // Earlier cards' sections: each one a Mac that used an earlier version never closed, on
  // the Mac or in this browser.
  assert.deepEqual(showPreviousChanges(server(true), []), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    simplerId,
    lighterId,
    quietModelsId,
    previousChangedId,
  ]);
  assert.deepEqual(showPreviousChanges(server(true, [previousChangedId]), []), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    simplerId,
    lighterId,
    quietModelsId,
  ]);
  assert.deepEqual(showPreviousChanges(server(true), [previousChangedId]), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    simplerId,
    lighterId,
    quietModelsId,
  ]);
  assert.deepEqual(showPreviousChanges(server(true, [quietModelsId]), []), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    'models-modes-2026-10',
    'rules-off-2026-10',
    'steady-pulse-2026-10',
    simplerId,
    lighterId,
    previousChangedId,
  ]);
  assert.deepEqual(
    showPreviousChanges(server(true), [
      'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
      CONTROL_ID,
      'models-modes-2026-10',
      'rules-off-2026-10',
      'steady-pulse-2026-10',
      simplerId,
      lighterId,
      quietModelsId,
      previousChangedId,
    ]),
    [],
  );
  assert.deepEqual(showPreviousChanges(server(false), []), []); // a new install
  assert.deepEqual(showPreviousChanges(offline, []), []);
  assert.deepEqual(showPreviousChanges(null, []), []);
  // Closed beta 52's card but not the beta 47–48 one: never shows 52's section again.
  const closed52 = server(true, [previousChangedId]);
  assert.deepEqual(
    whatsChangedSections(
      'manager',
      false,
      showEarlierChanges(closed52, []),
      showPreviousChanges(closed52, []),
    ),
    [
      paidBuildChanges,
      privacy('fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', simplerId, lighterId, quietModelsId),
    ],
  );
  // Never closed any: newest first, then 53's, 52's, then the beta 47–48 card's. The order
  // comes from previousChangedIds, not from the ids passed in; unknown ids are ignored.
  assert.deepEqual(
    whatsChangedSections('manual', true, true, [
      previousChangedId,
      'next-note',
      quietModelsId,
    ]),
    [paidBuildChanges, { heading: privacyHeading, items: [USAGE_52] }, manualChanges],
  );
  // Only quiet-models missed: no privacy section at all.
  assert.deepEqual(whatsChangedSections('manual', true, false, [quietModelsId]), [
    paidBuildChanges,
  ]);
});

test('beta 55: a lighter dashboard, its own card, shown to updating Macs only', () => {
  // A new id, so everyone who used an earlier version sees it once (Review C10).
  // Beta 56's card now sits before it, and beta 57's is the newest: beta 55's card is the
  // second of the earlier ones.
  const lighterId = 'lighter-dashboard-2026-10';
  assert.equal(previousChangedIds[19], lighterId);
  assert.deepEqual(previousNotes[lighterId], [USAGE_55]);
  assert.ok(!previousChangedIds.includes(whatsChangedId));
  // Release prep locked beta 55 = 1.36.74: a Mac set up on it already has its changes.
  assert.equal(changedSince[lighterId], '1.36.74');
  assert.equal(newSinceSetup(lighterId, '1.36.74'), false);
  assert.equal(newSinceSetup(whatsChangedId, '1.36.72'), true);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (returning, setupVersion, seen = []) => ({
    ...server(returning, seen),
    setupVersion,
  });
  // A fresh install on beta 55: no card. After its first update: the card.
  assert.equal(
    shouldShowWhatsChanged({ ...base, server: mac(false, '1.36.73') }),
    false,
  );
  assert.equal(
    shouldShowWhatsChanged({ ...base, server: mac(true, '1.36.73') }),
    true,
  );
  // Updating from beta 53 (1.36.72): beta 56's and 55's sections. From beta 52 (1.36.71) or
  // earlier: beta 53's section still follows them.
  assert.deepEqual(
    whatsChangedSections(
      'manager',
      true,
      false,
      showPreviousChanges(mac(true, '1.36.72'), []),
    ),
    [paidBuildChanges, privacy('fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'simpler-layout-2026-10', lighterId)],
  );
  for (const setupVersion of ['1.36.71', '1.36.66', null])
    assert.deepEqual(
      whatsChangedSections(
        'manager',
        true,
        false,
        showPreviousChanges(mac(true, setupVersion), []),
      ),
      setupVersion === '1.36.71'
        ? [paidBuildChanges, { heading: privacyHeading, items: [USE_656, GRADE_655, USAGE_652, USAGE_65, FLEET_64, PAY_63, PRIVACY_56, USAGE_55] }]
        : [
            paidBuildChanges,
            { heading: privacyHeading, items: [USE_656, GRADE_655, USAGE_652, USAGE_65, FLEET_64, PAY_63, PRIVACY_56, USAGE_55, USAGE_52] },
          ],
      String(setupVersion),
    );
  // Closed beta 53's card (on the Mac or in this browser): only the newer sections.
  assert.deepEqual(
    showPreviousChanges(mac(true, '1.36.71', ['quiet-models-2026-10']), []),
    ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, 'models-modes-2026-10', 'rules-off-2026-10', 'steady-pulse-2026-10', 'simpler-layout-2026-10', 'lighter-dashboard-2026-10'], // all after 1.36.71
  );
  assert.deepEqual(
    showPreviousChanges(mac(true, '1.36.71'), ['quiet-models-2026-10']),
    ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, 'models-modes-2026-10', 'rules-off-2026-10', 'steady-pulse-2026-10', 'simpler-layout-2026-10', 'lighter-dashboard-2026-10'],
  );
  // The usage-data line stays word for word: an updating Mac still hears of it.
  // (1.63's line names the Darkbloom version, as its own card did; it passed its own word check.)
  for (const line of Object.values(previousNotes).flat().filter((l) => l !== PAY_63)) {
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer/i);
    assert.ok(line.length <= 240, line);
  }
});

test('setupVersion is read defensively', () => {
  assert.equal(
    validWhatsChangedStatus({ ...server(true), setupVersion: '1.36.72' }),
    true,
  );
  assert.equal(
    validWhatsChangedStatus({ ...server(true), setupVersion: null }),
    true,
  );
  // A Mac on an earlier version doesn't send it.
  assert.equal(validWhatsChangedStatus(server(true)), true);
  for (const setupVersion of ['development', '1.36', 1.36, {}, '1.36.72 '])
    assert.equal(
      validWhatsChangedStatus({ ...server(true), setupVersion }),
      false,
      String(setupVersion),
    );
});

test('key copy: a silent update explains itself, short bullets, a way to send ideas', () => {
  // Manual (and unknown): what Keep this Mac earning now does, and where to turn it off.
  const manual = manualChanges.items.join(' ');
  assert.match(
    manual,
    /^BloomGauge now keeps your chosen model running: it reloads it after Darkbloom unloads it for idleness/,
  );
  assert.match(
    manual,
    /restarts Darkbloom when it stops serving \(at most a few times a day\)/,
  );
  assert.match(manual, /Your model choice doesn’t change\./);
  assert.match(
    manual,
    /Turn this off in Control → Now → Keep this Mac earning\./,
  );
  // The earlier card's section (shown only to a Mac that never closed it): with the Manager
  // off only; the Manager's, power alerts and Why not earning? news were cut (Oct 8).
  assert.deepEqual(whatsChangedSections('manager', false, true), [
    paidBuildChanges,
  ]);
  for (const scope of ['manual', 'schedule', 'autopilot', 'stopped', null])
    for (const why of [false, true])
      assert.deepEqual(whatsChangedSections(scope, why, true), [
        paidBuildChanges,
        manualChanges,
      ]);
  assert.ok(manualChanges.items.length >= 2 && manualChanges.items.length <= 6);
  for (const line of manualChanges.items) {
    assert.ok(line.length <= 240, line);
    assert.doesNotMatch(line, /no earnings are lost/);
  }
  const card = readFileSync(
    new URL('../components/dashboard/whats-changed.tsx', import.meta.url),
    'utf8',
  );
  // Polish 1.62: one close (Got it) and no second feedback block; More → Help has the report
  // form and the same Slack channel.
  assert.match(card, /onClick=\{dismiss\}>\s*Got it/);
  assert.doesNotMatch(
    card,
    /Close what’s changed|whats-changed-feedback|feedbackAction/,
  );
  assert.match(card, /'X-Bloom-Action': 'whats-changed'/);
  assert.doesNotMatch(card, /#[0-9a-f]{3,6}\b/i);
  const tab = readFileSync(
    new URL('../components/dashboard/optimizer-tab.tsx', import.meta.url),
    'utf8',
  );
  assert.match(tab, /<AppScreen name="now">\s*<WhatsChanged \/>/);
  // 1.62 polish: also at the top of Overview, where people land, above the tour card and the
  // glance. Got it in one place closes the other copy too (both save the same 'seen'), and the
  // What's changed link opens only the copy on its own screen.
  const page = readFileSync(
    new URL('../app/page.tsx', import.meta.url),
    'utf8',
  );
  const home = page.slice(
    page.indexOf('<AppScreen name="overview">'),
    page.indexOf('<HomeGlance'),
  );
  assert.ok(home.indexOf('<WhatsChanged />') > 0);
  assert.ok(home.indexOf('<WhatsChanged />') < home.indexOf('<TourWelcomeCard'));
  assert.match(
    card,
    /window\.dispatchEvent\(new Event\(WHATS_CHANGED_CLOSED_EVENT\)\);\s*\}/,
  );
  assert.match(
    card,
    /addEventListener\(WHATS_CHANGED_CLOSED_EVENT, closed\)/,
  );
  assert.match(card, /if \(!onScreen\.current\) return;/);
  assert.match(card, /aria-labelledby=\{titleId\}/);
  // 1.62 polish: the way back to the card is a row of Now's Go to card; pass 3: named What's
  // new, the one name for release notes (DESIGN.md §6).
  assert.match(
    tab,
    /<StdCard title="Go to"[\s\S]*?label="What’s new"[\s\S]*?onClick=\{showWhatsChanged\}/,
  );
  assert.doesNotMatch(tab, /label="What’s changed"/);
});

test('no What’s changed text says “alarm”: that feature is the Offline notice', () => {
  /** Every string in a value (objects and arrays): each exported text, now and later. */
  const strings = (value) =>
    typeof value === 'string'
      ? [value]
      : value && typeof value === 'object'
        ? Object.values(value).flatMap(strings)
        : [];
  const texts = strings(Object.values(whatsChanged));
  assert.ok(texts.length > 15);
  for (const line of texts) assert.doesNotMatch(line, /alarm/i, line);
  const card = readFileSync(
    new URL('../components/dashboard/whats-changed.tsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(card, /alarm/i);
});

test('the Manager or Manual is read from the control status, defensively', () => {
  assert.equal(
    keepEarningScope({ keepEarning: { scope: 'manager' } }),
    'manager',
  );
  assert.equal(
    keepEarningScope({ keepEarning: { scope: 'manual' } }),
    'manual',
  );
  assert.equal(keepEarningScope({ at: 1 }), null); // a build without Guardian
  assert.equal(keepEarningScope({ keepEarning: { scope: 3 } }), null);
  assert.equal(keepEarningScope({ keepEarning: [] }), null);
  assert.equal(keepEarningScope(null), null);
  assert.equal(keepEarningScope('x'), null);
});

test('beta 56: a simpler layout, now the newest earlier card, shown to Macs set up before it', () => {
  // Beta 57 took the newest slot: beta 56's card is the newest of the earlier ones.
  const simplerId = 'simpler-layout-2026-10';
  assert.notEqual(whatsChangedId, simplerId);
  assert.equal(previousChangedIds[18], simplerId);
  assert.deepEqual(previousNotes[simplerId], [PRIVACY_56]);
  // Release prep locked beta 56 = 1.36.75: a Mac set up on it or later already has its changes.
  assert.equal(changedSince[simplerId], '1.36.75');
  assert.equal(newSinceSetup(simplerId, '1.36.75'), false);
  assert.equal(newSinceSetup(simplerId, '1.36.76'), false);
  assert.equal(newSinceSetup(simplerId, '1.36.74'), true);
  const mac = (returning, setupVersion, seen = []) => ({
    ...server(returning, seen),
    setupVersion,
  });
  // Set up on beta 57 or later: beta 58's section alone. On beta 56: beta 57's follows it
  // (no privacy lines of its own). On beta 55: beta 56's too. Earlier: beta 55's as well.
  const steadyId = 'steady-pulse-2026-10';
  const modesId = 'models-modes-2026-10';
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.76'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10']);
  assert.deepEqual(showPreviousChanges(mac(true, '1.61.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10']);
  assert.deepEqual(showPreviousChanges(mac(true, '1.59.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID]);
  assert.deepEqual(showPreviousChanges(mac(true, '1.58.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId]);
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.75'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10', steadyId]);
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.74'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10', steadyId, simplerId]);
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.73'), []), [
    'fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10',
    CONTROL_ID,
    modesId,
    'rules-off-2026-10',
    steadyId,
    simplerId,
    'lighter-dashboard-2026-10',
  ]);
  // Closed beta 56's card (on the Mac or in this browser): never shows its section again.
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.74', [simplerId]), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10', steadyId]);
  assert.deepEqual(showPreviousChanges(mac(true, '1.36.74'), [simplerId]), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10', steadyId]);
  // Andrew (Oct 6 20:2x), word for word: the switches' one home, and Stay in touch gone.
  assert.equal(
    PRIVACY_56,
    'Privacy switches are now in one place: More → Settings → Privacy. The Stay in touch box is gone; to reach us, ask in Slack.',
  );
  // Beta 56's line first, then beta 55's, for a Mac that missed both.
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [
      'lighter-dashboard-2026-10',
      simplerId,
    ]),
    [paidBuildChanges, { heading: privacyHeading, items: [PRIVACY_56, USAGE_55] }],
  );
});

test('beta 57: one scale for your earnings, its own card, the earlier cards after it', () => {
  // Beta 58 made it the newest earlier card; it has no privacy lines of its own.
  assert.equal(previousChangedIds[17], 'steady-pulse-2026-10');
  assert.deepEqual(previousNotes['steady-pulse-2026-10'], []);
  const whatsChangedId = 'steady-pulse-2026-10';
  // Release prep locked beta 57 = 1.36.76: a Mac set up on it or later already has its changes.
  assert.equal(changedSince[whatsChangedId], '1.36.76');
  assert.equal(newSinceSetup(whatsChangedId, '1.36.75'), true);
  assert.equal(newSinceSetup(whatsChangedId, '1.36.76'), false);
  assert.equal(steadyPulseChanges.heading, 'Switching off by default, one earnings scale');
  const text = steadyPulseChanges.items.join(' ');
  // Beta 57: switching stopping leads (BK Release's review, Oct 9).
  assert.match(text, /^Model switching is now off by default; the Manager keeps your model running\./);
  assert.match(text, /Darkbloom’s Autopilot, on Control → Now\. Saved switch rules keep running\./);
  assert.match(text, /Now ¢\/h has one fixed scale for your Mac, from its last 7 days on every model/);
  assert.match(text, /reads the same at any hour and on any model/);
  assert.match(text, /The hour graph uses the same scale and marks the rare moments above it\./);
  assert.match(text, /Fair, Good and Great on your Mac’s own scale, and On fire above its best hours/);
  assert.match(text, /Manager’s rule marks its zones on the same scale/);
  assert.match(text, /it’s on Darkbloom’s side and doesn’t send a problem report/);
  assert.match(text, /Fewer needless restarts/);
  assert.doesNotMatch(text, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer/);
  assert.ok(steadyPulseChanges.items.length <= 6);
  for (const line of steadyPulseChanges.items)
    assert.ok(line.length <= 240, line);
  // The newest section first, then beta 56's privacy line for a Mac that missed it.
  assert.deepEqual(
    whatsChangedSections('manager', true, false, ['simpler-layout-2026-10']),
    [paidBuildChanges, { heading: privacyHeading, items: [PRIVACY_56] }],
  );
  // Beta 57's bundled release notes were replaced by 58's (see the beta 58 test).
});

test('What’s changed uses the glossary words: no pace, demand point, quiet/busy, today so far, rate', async () => {
  const m = await import('./whats-changed.ts');
  const all = Object.values(m)
    .filter((v) => v && typeof v === 'object' && Array.isArray(v.items))
    .flatMap((s) => [s.heading, ...s.items])
    .join(' ');
  assert.ok(all.length > 500);
  assert.doesNotMatch(
    all,
    /\bpace\b|demand point|\bquiet\b|\bbusy\b|today so far|rate right now|hour’s estimate|outlook|forecast|tokens\s*\/\s*(min|s)\b|Warm & serving|[Oo]ptimi/i,
  );
});

test('beta 58: switch rules Off · Manager · Custom, its own card, the earlier cards after it', () => {
  // 1.59 made it the newest earlier card (1.61 now sits before that); it has no privacy lines
  // of its own.
  const whatsChangedId = 'rules-off-2026-10';
  assert.equal(previousChangedIds[16], 'rules-off-2026-10');
  assert.deepEqual(previousNotes[whatsChangedId], []);
  // Release prep locked 58 = 1.58.0: a Mac set up on it or later already has its changes.
  assert.equal(changedSince[whatsChangedId], '1.58.0');
  assert.equal(newSinceSetup(whatsChangedId, '1.36.76'), true);
  assert.equal(newSinceSetup(whatsChangedId, '1.58.0'), false);
  assert.equal(rulesOffChanges.heading, 'Switch rules: Off, Manager or Custom');
  const text = rulesOffChanges.items.join(' ');
  // The rule page's own three words (components/dashboard/switch-rules.tsx), Off first.
  assert.match(text, /^Switch rules are now Off, Manager or Custom rules, in Control → Manager’s rule\./);
  assert.match(text, /Off is the default; saved rules keep running, and Only my rules is now Custom rules\./);
  // The Autopilot card's own row name (components/dashboard/autopilot-earnings.tsx).
  assert.match(text, /Darkbloom’s floor \(estimated\)/);
  assert.match(text, /Pair tests and the other old strategies are gone\./);
  assert.match(text, /waits them out instead of restarting your Mac/);
  assert.doesNotMatch(text, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|110/);
  assert.ok(rulesOffChanges.items.length <= 4);
  for (const line of rulesOffChanges.items) assert.ok(line.length <= 200, line);
  // The newest section first; beta 57's card adds no privacy line, beta 56's does.
  assert.deepEqual(
    whatsChangedSections('manager', true, false, ['steady-pulse-2026-10', 'simpler-layout-2026-10']),
    [paidBuildChanges, { heading: privacyHeading, items: [PRIVACY_56] }],
  );
  assert.deepEqual(whatsChangedSections('manager', true, false, ['steady-pulse-2026-10']), [
    paidBuildChanges,
  ]);
  // 1.58's bundled release notes were replaced by 59's (see the 1.59 test).
});

test('1.59: Manual · Manager · Autopilot, now the newest earlier card, shown to Macs set up before it', () => {
  // 1.61 took the newest slot; 1.59's card has no privacy lines of its own.
  const modesId = 'models-modes-2026-10';
  assert.equal(previousChangedIds[15], modesId);
  assert.deepEqual(previousNotes[modesId], []);
  // Release prep locked 59 = 1.59.0: a Mac set up on it or later already has its changes.
  assert.equal(changedSince[modesId], '1.59.0');
  assert.equal(newSinceSetup(modesId, '1.58.0'), true);
  assert.equal(newSinceSetup(modesId, '1.59.0'), false);
  // Andrew's words (Oct 9 14:1x), with the mode buttons' own names (optimizer-control.tsx).
  assert.equal(modesChanges.heading, 'Models: Manual, Manager or Autopilot');
  assert.deepEqual(modesChanges.items, [
    'Control → Now has three modes: Manual (you pick the models), Manager (keeps the best model running) or Autopilot (Darkbloom manages which models are loaded).',
    'Manual can run several models at once and warns you when they won’t all fit in memory.',
    'If you had a model pinned, this Mac is now in Manual with that model.',
  ]);
  // Every Mac sees the newest section first; 1.59's and 1.58's cards add no privacy line,
  // beta 56's does.
  for (const scope of ['manager', 'manual', 'autopilot', null])
    assert.deepEqual(whatsChangedSections(scope, true, false, [modesId, 'rules-off-2026-10']), [
      paidBuildChanges,
    ]);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [modesId, 'rules-off-2026-10', 'simpler-layout-2026-10']),
    [paidBuildChanges, { heading: privacyHeading, items: [PRIVACY_56] }],
  );
  // A Mac set up on 1.59.0 or later has 1.59's changes; one set up on 1.58.0 does not.
  const mac = (setupVersion) => ({ available: true, returning: true, seen: [], setupVersion });
  assert.deepEqual(showPreviousChanges(mac('1.61.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10']);
  assert.deepEqual(showPreviousChanges(mac('1.59.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID]);
  assert.deepEqual(showPreviousChanges(mac('1.58.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId]);
  assert.deepEqual(showPreviousChanges(mac('1.36.76'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', CONTROL_ID, modesId, 'rules-off-2026-10']);
});

test('1.62: three tabs, the menu bar and phone setup, now an earlier card, still says what it said', () => {
  const newId = 'new-home-2026-10';
  const tourId = 'tour-2026-10';
  const controlId = 'control-analysis-2026-10';
  // 1.63's card is the newest; this one is the newest earlier card and has no privacy lines.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[12], newId);
  assert.deepEqual(previousNotes[newId], []);
  assert.equal(previousChangedIds[13], tourId);
  assert.deepEqual(previousNotes[tourId], []);
  // It ships in 1.62.0: a Mac set up on that version or later had these changes from the start.
  assert.equal(changedSince[newId], '1.62.0');
  assert.equal(newSinceSetup(newId, '1.59.0'), true);
  assert.equal(newSinceSetup(newId, '1.61.2'), true);
  assert.equal(newSinceSetup(newId, '1.62.0'), false);
  assert.equal(newSinceSetup(newId, '1.63.0'), false);
  // Few words (Andrew, Oct 14): short lines, the pointer to the full list last.
  assert.equal(newHomeChanges.heading, 'A new home, menu bar and phone setup');
  assert.deepEqual(newHomeChanges.items, [
    'Three tabs now: Earnings, Control and Analysis. Earnings opens on Overview. Analysis has Models, Network and Activity.',
    'The flower in the menu bar opens a small panel with your earnings and quick controls.',
    'Set up on your phone: a button at the top until you have, with a private link or Tailscale.',
    'Manager Switching Rules: Standard (was Manager) now switches on pay now. Set Off to stop it.',
    'A request running a long time shows “Working on a long request”, with Force restart.',
    // The redesign: ¢/h and the Notifications move (settings-screen.tsx), checked below.
    'Every rate is in ¢/h.',
    'Notifications moved to More → Settings, with Demand watch.',
    'The full list is in More → Help → What’s new.',
  ]);
  for (const line of newHomeChanges.items) {
    assert.ok(line.length <= 140, line);
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta/i, line);
  }
  // The places it names exist: the three tabs and their pages, the menu bar panel, the phone
  // button and Help's What’s new.
  const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
  const nav = read('../components/dashboard/app-navigation.tsx');
  for (const label of ["'Earnings'", "'Control'", "'Analysis'", "'Overview'", "'Models'", "'Network'", "'Activity'", "'Manager Switching Rules'"])
    assert.ok(nav.includes(label), label);
  assert.match(
    read('../components/dashboard/phone-setup.tsx'),
    /Set up on your phone/,
  );
  // Where the tokens gauge went: Activity's own gauge.
  assert.match(
    read('../components/dashboard/traffic-pulse.tsx'),
    /'tokens \/ hour'/,
  );
  assert.match(
    read('../components/dashboard/settings-screen.tsx'),
    /<NotificationSettings \/>/,
  );
  assert.match(
    read('../components/dashboard/notification-settings.tsx'),
    /label="Demand watch"/,
  );
  // 1.62 polish: a row of Help's App updates card.
  assert.match(read('../components/dashboard/update-settings.tsx'), /<NavRow label="What’s new" onClick=\{showNotes\} \/>/);
  // The card's id and version stay pinned: it shipped in 1.62.0.
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.59.0', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac that never closed 1.61.2's and 1.61's cards is still due them, and 1.62's now too.
  const stuck = mac();
  assert.deepEqual(showPreviousChanges(stuck, []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', newId, tourId, controlId]);
  // Set up on 1.62.0 it had these changes from the start (1.63's, 1.64's, 1.64.1's, 1.65's, 1.65.2's, 1.65.3's and 1.65.4's cards are due).
  assert.deepEqual(showPreviousChanges(mac([], '1.62.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10']);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.62.0') }), true); // 1.65.9's card
});

test('1.65.9: a paying model missing from the Manager list, its own card, shown to every Mac that updates to it', () => {
  const newId = 'paid-build-2026-11';
  const stuckId = 'fewer-stuck-2026-11';
  const heldId = 'held-switch-2026-11';
  const useId = 'manager-use-2026-11';
  const sandboxId = 'sandbox-pay-2026-11';
  const oneId = 'one-manager-2026-10';
  assert.equal(whatsChangedId, newId);
  assert.ok(!previousChangedIds.includes(newId));
  assert.equal(previousChangedIds[0], stuckId);
  assert.equal(previousChangedIds[1], heldId);
  // It ships in 1.65.9: a Mac set up on that version or later had these changes from the start.
  assert.equal(changedSince[newId], '1.65.9');
  assert.equal(newSinceSetup(newId, '1.65.8'), true);
  assert.equal(newSinceSetup(newId, '1.65.9'), false);
  // Few words (Andrew, Oct 14): two short lines, no privacy line (nothing new is sent), the pointer last.
  assert.equal(paidBuildChanges.heading, 'See when a paying model is missing from your Manager list');
  assert.equal(paidBuildChanges.items.length, 3);
  assert.match(paidBuildChanges.items[0], /^If your Manager list has a model build that pays nothing/);
  assert.match(paidBuildChanges.items[1], /not in your Manager list/);
  assert.equal(paidBuildChanges.items[2], 'The full list is in More → Help → What’s new.');
  for (const line of paidBuildChanges.items) {
    assert.ok(line.length <= 240, line);
    assert.doesNotMatch(line, /\$|Bloomkeeper|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta|home|earn more|uplift|Privacy/i, line);
  }
  // A Mac that skipped 1.65.8 (and 1.65.7) hears nothing more from them (no privacy lines); one that
  // skipped 1.65.6 too hears its Manager-use line; one that skipped 1.65.5 too, its move grade.
  assert.deepEqual(whatsChangedSections('manager', true, false, [stuckId, heldId]), [paidBuildChanges]);
  assert.deepEqual(whatsChangedSections('manager', true, false, [stuckId, heldId, useId]), [
    paidBuildChanges,
    { heading: privacyHeading, items: [USE_656] },
  ]);
  assert.deepEqual(whatsChangedSections('manual', true, false, [stuckId, heldId, useId, sandboxId, oneId]), [
    paidBuildChanges,
    { heading: privacyHeading, items: [USE_656, GRADE_655] },
  ]);
  assert.deepEqual(whatsChangedSections('manual', true, false, [oneId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.8', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  const stuck = mac(); // 1.65.8's card never closed
  assert.equal(shouldShowWhatsChanged({ ...base, server: stuck }), true);
  assert.deepEqual(showPreviousChanges(stuck, []), []);
  assert.deepEqual(showPreviousChanges(mac([], '1.65.7'), []), [stuckId]);
  assert.deepEqual(showPreviousChanges(mac([], '1.65.6'), []), [stuckId, heldId])
  assert.deepEqual(showPreviousChanges(mac([], '1.65.5'), []), [stuckId, heldId, useId]);
  assert.deepEqual(showPreviousChanges(mac([], '1.65.4'), []), [stuckId, heldId, useId, sandboxId]);
  // Set up on 1.65.9 or later it had these changes from the start: no card.
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
  // Closed on the phone or in this browser: no card. A new install: none.
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), false);
  assert.equal(shouldShowWhatsChanged({ server: mac(), localSeen: [newId], earlierUseHere: true }), false);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.8', false) }), false);
});

test('1.65.8: fewer stuck models and no Terminal needed, now the newest earlier card, still says what it said', () => {
  const newId = 'fewer-stuck-2026-11';
  const heldId = 'held-switch-2026-11';
  // 1.65.9's card is the newest; this one is the newest earlier card, with no privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[0], newId);
  assert.equal(previousChangedIds[1], heldId);
  assert.deepEqual(previousNotes[newId], []);
  // The card's id and version stay pinned: it shipped in 1.65.8.
  assert.equal(changedSince[newId], '1.65.8');
  assert.equal(newSinceSetup(newId, '1.65.7'), true);
  assert.equal(newSinceSetup(newId, '1.65.8'), false);
  // Its words, unchanged.
  assert.equal(fewerStuckChanges.heading, 'Fewer stuck models, no Terminal needed');
  assert.equal(fewerStuckChanges.items.length, 3);
  assert.equal(
    fewerStuckChanges.items[0],
    'Start Darkbloom and download models from the app or the menu bar. No Terminal needed.',
  );
  assert.match(fewerStuckChanges.items[1], /^The Manager moves off a model that can’t load/);
  assert.match(fewerStuckChanges.items[1], /paid nothing for in the last 7 days\.$/);
  assert.equal(fewerStuckChanges.items[2], 'The full list is in More → Help → What’s new.');
  // A Mac that missed it hears nothing more from it: it has no privacy line.
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.7', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.7 that never closed 1.65.7's card is due 1.65.8's.
  assert.deepEqual(showPreviousChanges(mac(), []), [newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.7: a Manager switch held while Darkbloom works says until when, now the newest earlier card, still says what it said', () => {
  const newId = 'held-switch-2026-11';
  const useId = 'manager-use-2026-11';
  // 1.65.9's card is the newest; this one is an earlier card, with no privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[1], newId);
  assert.equal(previousChangedIds[2], useId);
  assert.deepEqual(previousNotes[newId], []);
  // The card's id and version stay pinned: it shipped in 1.65.7.
  assert.equal(changedSince[newId], '1.65.7');
  assert.equal(newSinceSetup(newId, '1.65.6'), true);
  assert.equal(newSinceSetup(newId, '1.65.7'), false);
  // Its words, unchanged.
  assert.equal(heldSwitchChanges.heading, 'Manager switches no longer wait forever');
  assert.equal(heldSwitchChanges.items.length, 3);
  assert.match(heldSwitchChanges.items[0], /says until when/);
  assert.match(heldSwitchChanges.items[1], /^After 30 minutes the switch goes ahead/);
  assert.match(heldSwitchChanges.items[1], /finish and get paid/);
  assert.equal(heldSwitchChanges.items[2], 'The full list is in More → Help → What’s new.');
  // A Mac that missed it hears nothing more from it: it has no privacy line.
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.6', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.6 that never closed 1.65.6's card is due 1.65.7's and 1.65.8's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.6: how the Manager runs, now the newest earlier card, still says what it said', () => {
  const newId = 'manager-use-2026-11';
  const sandboxId = 'sandbox-pay-2026-11';
  // 1.65.9's card is the newest; this one is the newest earlier card, and keeps its privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[2], newId);
  assert.equal(previousChangedIds[3], sandboxId);
  assert.deepEqual(previousNotes[newId], [USE_656]);
  // The card's id and version stay pinned: it shipped in 1.65.6.
  assert.equal(changedSince[newId], '1.65.6');
  assert.equal(newSinceSetup(newId, '1.65.5'), true);
  assert.equal(newSinceSetup(newId, '1.65.6'), false);
  // Its words, unchanged.
  assert.equal(managerUseChanges.heading, 'The Activity log shows how the Manager runs');
  assert.equal(managerUseChanges.items.length, 3);
  assert.match(managerUseChanges.items[0], /^The Activity log adds a line/);
  assert.match(USE_656, /^Detailed usage data now also sends how many minutes/);
  assert.match(USE_656, /Turn it off any time in More → Settings → Privacy\.$/);
  assert.equal(managerUseChanges.items[2], 'The full list is in More → Help → What’s new.');
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.5', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.5 that never closed 1.65.6's card hears its privacy line after 1.65.8's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.5: Sandbox pay kept apart and graded Manager moves, now the newest earlier card, still says what it said', () => {
  const newId = 'sandbox-pay-2026-11';
  const oneId = 'one-manager-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card, and keeps its privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[3], newId);
  assert.equal(previousChangedIds[4], oneId);
  assert.deepEqual(previousNotes[newId], [GRADE_655]);
  assert.equal(changedSince[newId], '1.65.5');
  assert.equal(newSinceSetup(newId, '1.65.4'), true);
  assert.equal(newSinceSetup(newId, '1.65.5'), false);
  // Its words, unchanged.
  assert.equal(sandboxPayChanges.heading, 'Sandbox pay kept apart, real Macs-like-yours ranges, and graded Manager moves');
  assert.equal(sandboxPayChanges.items.length, 4);
  assert.match(sandboxPayChanges.items[0], /no longer count as pay for any model/);
  assert.match(sandboxPayChanges.items[1], /real 3-hour low and high/);
  assert.match(GRADE_655, /^Detailed usage data now also sends a grade for each move/);
  assert.equal(sandboxPayChanges.items[3], 'The full list is in More → Help → What’s new.');
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.4', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.4 that never closed 1.65.5's card hears its privacy line after 1.65.8's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.4: one clear Manager, near-live shared pay and your own agent, now the newest earlier card, still says what it said', () => {
  const newId = 'one-manager-2026-10';
  const cacheId = 'cache-wait-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card, with no privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[4], newId);
  assert.equal(previousChangedIds[5], cacheId);
  assert.deepEqual(previousNotes[newId], []);
  // The card's id and version stay pinned: it shipped in 1.65.4.
  assert.equal(changedSince[newId], '1.65.4');
  assert.equal(newSinceSetup(newId, '1.65.3'), true);
  assert.equal(newSinceSetup(newId, '1.65.4'), false);
  // Its words, unchanged.
  assert.equal(
    oneManagerChanges.heading,
    'One clear Manager, near-live shared pay, and connect your own agent',
  );
  assert.equal(oneManagerChanges.items.length, 4);
  assert.match(oneManagerChanges.items[0], /one model it is aiming for and one status/);
  assert.match(oneManagerChanges.items[1], /within minutes/);
  assert.match(oneManagerChanges.items[2], /MCP server/);
  assert.equal(oneManagerChanges.items[3], 'The full list is in More → Help → What’s new.');
  // A Mac that missed it hears nothing more from it: it has no privacy line.
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.3', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.3 that never closed 1.65.4's card is due it too, after 1.65.7's, 1.65.6's and 1.65.5's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.3: switches wait out the cache limit and Rules stay reachable under Autopilot, now the newest earlier card, still says what it said', () => {
  const newId = 'cache-wait-2026-10';
  const recommendedId = 'recommended-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card, with no privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[5], newId);
  assert.equal(previousChangedIds[6], recommendedId);
  assert.deepEqual(previousNotes[newId], []);
  // The card's id and version stay pinned: it shipped in 1.65.3.
  assert.equal(changedSince[newId], '1.65.3');
  assert.equal(newSinceSetup(newId, '1.65.2'), true);
  assert.equal(newSinceSetup(newId, '1.65.3'), false);
  // Its words, unchanged.
  assert.equal(
    cacheWaitChanges.heading,
    'Switches wait out the cache limit, and Rules stay reachable under Autopilot',
  );
  assert.equal(cacheWaitChanges.items.length, 3);
  assert.match(cacheWaitChanges.items[0], /file cache/);
  assert.match(cacheWaitChanges.items[0], /waits out the minute/);
  assert.match(cacheWaitChanges.items[1], /With Autopilot on/);
  assert.match(cacheWaitChanges.items[1], /Rules opens/);
  assert.equal(cacheWaitChanges.items[2], 'The full list is in More → Help → What’s new.');
  // A Mac that missed it hears nothing more from it: it has no privacy line.
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.2', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.2 that never closed 1.65.2's card is due 1.65.3's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.2: the Manager runs Recommended or your pick, now the newest earlier card, still says what it said', () => {
  const newId = 'recommended-2026-10';
  const sharedId = 'shared-pay-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[6], newId);
  assert.equal(previousChangedIds[7], sharedId);
  // The card's id and version stay pinned: it shipped in 1.65.2.
  assert.equal(changedSince[newId], '1.65.2');
  assert.equal(newSinceSetup(newId, '1.65.1'), true);
  assert.equal(newSinceSetup(newId, '1.65.2'), false);
  // Andrew's OK'd words (Oct 29), unchanged.
  assert.equal(recommendedChanges.heading, 'The Manager runs Recommended or your pick');
  assert.equal(recommendedChanges.items.length, 6);
  assert.match(recommendedChanges.items[0], /runs Recommended/);
  assert.match(recommendedChanges.items[0], /A model you had chosen stays your pick\.$/);
  assert.match(recommendedChanges.items[1], /says where it comes from/);
  assert.match(recommendedChanges.items[2], /shadow mode/);
  assert.match(recommendedChanges.items[3], /hourly summaries from the 7 days before/);
  assert.match(recommendedChanges.items[3], /Turn it off any time in More → Settings → Privacy\.$/);
  assert.match(recommendedChanges.items[4], /Worth running\? card/);
  assert.equal(recommendedChanges.items[5], 'The full list is in More → Help → What’s new.');
  // The places it names exist: the Privacy switch and the Worth running? card.
  const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
  assert.match(read('./privacy.ts'), /title: 'Share detailed usage data'/);
  assert.match(read('../components/dashboard/worth-running.tsx'), /Worth running\?/);
  // A Mac that never closed it still hears its detailed usage line, word for word, after 1.65.4's card.
  assert.deepEqual(previousNotes[newId], [recommendedChanges.items[3]]);
  assert.equal(USAGE_652, recommendedChanges.items[3]);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [newId]),
    [paidBuildChanges, { heading: privacyHeading, items: [USAGE_652] }],
  );
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.1', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.1 that never closed 1.65.1's card is due 1.65.2's.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', newId]);
  assert.deepEqual(showPreviousChanges(mac([], '1.65.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', newId, sharedId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId]) }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.65.1: real pay from more Macs like yours and a fuller activity log, now the newest earlier card, still says what it said', () => {
  const newId = 'shared-pay-2026-10';
  const payId = 'expected-pay-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card, with no privacy line.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[7], newId);
  assert.equal(previousChangedIds[8], payId);
  assert.deepEqual(previousNotes[newId], []);
  // The card's id and version stay pinned: it shipped in 1.65.1.
  assert.equal(changedSince[newId], '1.65.1');
  assert.equal(newSinceSetup(newId, '1.65.0'), true);
  assert.equal(newSinceSetup(newId, '1.65.1'), false);
  assert.equal(
    sharedPayChanges.heading,
    'Real pay from more Macs like yours, and a fuller activity log',
  );
  assert.deepEqual(sharedPayChanges.items, [
    'For a model your Mac hasn’t served lately, expected pay now uses what Macs with your chip were really paid once 3 or more of them share it, instead of list price.',
    'The Activity log now shows the controls you use, such as changing model, the Manager on and off, and your pay levels.',
    'The full list is in More → Help → What’s new.',
  ]);
  // A Mac that missed it hears nothing more from it: it has no privacy line.
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
});

test('1.65: one expected pay figure, your own levels and an activity log, now the newest earlier card, still says what it said', () => {
  const newId = 'expected-pay-2026-10';
  const turnOnId = 'manager-turn-on-2026-10';
  // 1.65.9's card is the newest; this one is the newest earlier card.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[8], newId);
  assert.equal(previousChangedIds[9], turnOnId);
  // The card's id and version stay pinned: it shipped in 1.65.0.
  assert.equal(changedSince[newId], '1.65.0');
  assert.equal(newSinceSetup(newId, '1.64.1'), true);
  assert.equal(newSinceSetup(newId, '1.64.0'), true);
  assert.equal(newSinceSetup(newId, '1.65.0'), false);
  // Few words (Andrew, Oct 14): short lines, the pointer to the full list last. The privacy line is
  // Share detailed usage data (lib/activity-sharing.ts): new, and on by default for every Mac
  // (Andrew, Oct 28), with a one-time notice.
  assert.equal(
    expectedPayChanges.heading,
    'One expected pay figure, your own levels and an activity log',
  );
  assert.equal(expectedPayChanges.items.length, 6);
  assert.match(expectedPayChanges.items[0], /one expected pay figure/);
  assert.match(expectedPayChanges.items[1], /Set levels on the Model demand card/);
  assert.match(expectedPayChanges.items[2], /switches live, without restarting Darkbloom/);
  assert.match(expectedPayChanges.items[3], /no model is loaded/);
  assert.match(expectedPayChanges.items[3], /Pause on battery/);
  assert.match(expectedPayChanges.items[4], /Detailed usage data is now on/);
  assert.match(expectedPayChanges.items[4], /pseudonymous/);
  assert.match(expectedPayChanges.items[4], /Turn it off any time in More → Settings → Privacy/);
  assert.match(expectedPayChanges.items[4], /More → Settings → Privacy/);
  assert.match(expectedPayChanges.items[5], /Activity log/);
  assert.match(expectedPayChanges.items[5], /The full list is in More → Help → What’s new\.$/);
  for (const line of expectedPayChanges.items) {
    assert.ok(line.length <= 240, line);
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta/i, line);
  }
  // The places it names exist: the Privacy switch and Help's Activity log row.
  const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
  assert.match(read('./privacy.ts'), /title: 'Share detailed usage data'/);
  assert.match(read('../components/dashboard/help-screen.tsx'), /label="Activity log"/);
  // A Mac that never closed it still hears its detailed usage line, word for word, after 1.65.4's card.
  assert.deepEqual(previousNotes[newId], [expectedPayChanges.items[4]]);
  assert.equal(USAGE_65, expectedPayChanges.items[4]);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [newId]),
    [paidBuildChanges, { heading: privacyHeading, items: [USAGE_65] }],
  );
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.65.0', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.65.0 that never closed 1.65's card had its changes from the start; 1.65.1's, 1.65.2's and 1.65.3's are due.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10']);
  // A Mac on 1.64.1 is still due it, after 1.65.4's card.
  assert.deepEqual(showPreviousChanges(mac([], '1.64.1'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId], '1.64.1') }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.64.1: the Manager turns on from Manual again, now the newest earlier card, still says what it said', () => {
  const newId = 'manager-turn-on-2026-10';
  const fleetId = 'fleet-switch-2026-10';
  // 1.65.9's card is the newest; 1.65's is the newest earlier card, then this one.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[9], newId);
  assert.equal(previousChangedIds[10], fleetId);
  // The card's id and version stay pinned: it shipped in 1.64.1.
  assert.equal(changedSince[newId], '1.64.1');
  assert.equal(newSinceSetup(newId, '1.64.0'), true);
  assert.equal(newSinceSetup(newId, '1.64.1'), false);
  // Few words (Andrew, Oct 14): short lines, the pointer to the full list last. No privacy line:
  // nothing here touches anonymous usage data.
  assert.equal(turnOnChanges.heading, 'Manager turn-on fixed, and long requests left to finish');
  assert.equal(turnOnChanges.items.length, 6);
  assert.match(turnOnChanges.items[0], /turns on from Manual/);
  assert.match(turnOnChanges.items[1], /says why and what to do next/);
  assert.match(turnOnChanges.items[2], /Qwen request/);
  assert.match(turnOnChanges.items[2], /30 minutes/);
  // The status words of 1.64.1 (lib/live-status.ts), the same ones the status itself shows.
  assert.match(turnOnChanges.items[3], /“Working on a long request”/);
  assert.match(turnOnChanges.items[3], /“Looks stuck”/);
  assert.match(turnOnChanges.items[4], /Cache cleanup/);
  assert.equal(turnOnChanges.items[5], 'The full list is in More → Help → What’s new.');
  for (const line of turnOnChanges.items) {
    assert.ok(line.length <= 140, line);
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta|privacy|usage data/i, line);
  }
  // A Mac that never closed it gets no privacy line from it after 1.65.4's card.
  assert.deepEqual(previousNotes[newId], []);
  assert.deepEqual(whatsChangedSections('manager', true, false, [newId]), [paidBuildChanges]);
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.64.1', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.64.1 that never closed 1.64.1's card had its changes from the start; 1.65's card is due.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10']);
  // A Mac on 1.64.0 is still due it, after 1.65.1's and 1.65's cards.
  assert.deepEqual(showPreviousChanges(mac([], '1.64.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId], '1.64.0') }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.64: faster Manager switches, near-zero pay alerts and a fleet view, now an earlier card, still says what it said', () => {
  const newId = 'fleet-switch-2026-10';
  const payId = 'pay-demand-2026-10';
  // 1.65.9's card is the newest; 1.65's and 1.64.1's come before this one.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[10], newId);
  assert.equal(previousChangedIds[11], payId);
  // The card's id and version stay pinned: it shipped in 1.64.0.
  assert.equal(changedSince[newId], '1.64.0');
  assert.equal(newSinceSetup(newId, '1.63.0'), true);
  assert.equal(newSinceSetup(newId, '1.63.2'), true);
  assert.equal(newSinceSetup(newId, '1.64.0'), false);
  // Few words (Andrew, Oct 14): short lines, the pointer to the full list last. The privacy line is
  // the pay summary news (part of anonymous usage data, one switch).
  assert.equal(
    fleetChanges.heading,
    'Faster Manager switches, near-zero pay alerts and a fleet view',
  );
  assert.equal(fleetChanges.items.length, 6);
  assert.match(fleetChanges.items[0], /without restarting Darkbloom/);
  assert.match(fleetChanges.items[1], /near-zero pay jobs/);
  assert.match(fleetChanges.items[2], /Macs like yours/);
  assert.match(fleetChanges.items[3], /Tailscale/);
  assert.match(fleetChanges.items[4], /weekly pay summary/);
  assert.match(fleetChanges.items[4], /first-token times/);
  assert.match(fleetChanges.items[4], /More → Settings → Privacy/);
  assert.equal(fleetChanges.items[5], 'The full list is in More → Help → What’s new.');
  for (const line of fleetChanges.items) {
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta/i, line);
  }
  // A Mac that never closed it still hears its pay summary line, word for word, after 1.65.4's card.
  assert.deepEqual(previousNotes[newId], [FLEET_64]);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [newId]),
    [paidBuildChanges, { heading: privacyHeading, items: [FLEET_64] }],
  );
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.64.0', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.64.0 that never closed 1.64's card had its changes from the start; 1.65's and 1.64.1's cards are due.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10']);
  // A Mac on 1.63.0 is still due it, after 1.65.1's, 1.65's and 1.64.1's cards.
  assert.deepEqual(showPreviousChanges(mac([], '1.63.0'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId], '1.63.0') }), true); // 1.65.9's card
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([], '1.65.9') }), false);
});

test('1.63: expected pay by model and network demand, now an earlier card, still says what it said', () => {
  const newId = 'pay-demand-2026-10';
  const homeId = 'new-home-2026-10';
  // 1.65.9's card is the newest; 1.65's, 1.64.1's and 1.64's cards come before this one.
  assert.notEqual(whatsChangedId, newId);
  assert.equal(previousChangedIds[11], newId);
  assert.equal(previousChangedIds[12], homeId);
  // The card's id and version stay pinned: it shipped in 1.63.0.
  assert.equal(changedSince[newId], '1.63.0');
  assert.equal(newSinceSetup(newId, '1.62.2'), true);
  assert.equal(newSinceSetup(newId, '1.63.0'), false);
  assert.equal(
    payDemandChanges.heading,
    'Expected pay by model, network demand and a steadier Manager',
  );
  assert.equal(payDemandChanges.items.length, 6);
  assert.match(payDemandChanges.items[4], /weekly pay summary/);
  // A Mac that never closed it still hears its pay summary line, word for word, after 1.65.4's card.
  assert.deepEqual(previousNotes[newId], [payDemandChanges.items[4]]);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, [newId]),
    [paidBuildChanges, { heading: privacyHeading, items: [payDemandChanges.items[4]] }],
  );
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.63.0', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  // A Mac set up on 1.63.0 that never closed 1.63's card had its changes from the start; 1.65's, 1.64.1's and 1.64's cards are due.
  assert.deepEqual(showPreviousChanges(mac(), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10']);
  // A Mac on 1.62.2 is still due it, after 1.65's, 1.64.1's and 1.64's cards.
  assert.deepEqual(showPreviousChanges(mac([homeId], '1.62.2'), []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', newId]);
  assert.equal(shouldShowWhatsChanged({ ...base, server: mac([newId], '1.62.2') }), true); // 1.65.9's card
});

test('1.61.2: the tour card, now an earlier card, still says what it said', () => {
  const tourId = 'tour-2026-10';
  assert.notEqual(whatsChangedId, tourId);
  assert.equal(changedSince[tourId], '1.61.2');
  assert.equal(newSinceSetup(tourId, '1.61.1'), true);
  assert.equal(newSinceSetup(tourId, '1.61.2'), false);
  assert.equal(tourChanges.heading, 'A tour of BloomGauge');
  assert.deepEqual(tourChanges.items, [
    'More → Tour walks through Earnings, Demand and Analysis with example numbers: what each tile means and what to do when earnings drop.',
    'A new Mac now shows what it is still learning in its first week.',
    'The full list is in More → Help → What’s new.',
  ]);
});

test('1.61: Control, the switch card and Analysis, now the newest earlier card, so no updating Mac misses the news', () => {
  const controlId = 'control-analysis-2026-10';
  // The newer cards took the first slots; 1.61's card follows 1.61.2's and has no privacy
  // lines of its own.
  assert.equal(previousChangedIds[14], controlId);
  assert.deepEqual(previousNotes[controlId], []);
  assert.notEqual(whatsChangedId, controlId);
  // Release prep locked 61 = 1.61.0 (1.59.1 and 1.60 were never published): a Mac set up on it
  // or later already has its changes.
  assert.equal(changedSince[controlId], '1.61.0');
  assert.equal(newSinceSetup(controlId, '1.59.0'), true);
  assert.equal(newSinceSetup(controlId, '1.61.0'), false);
  // Few words (Andrew, Oct 14): four short lines, the pointer to the full list last.
  assert.equal(controlChanges.heading, 'Control, switch card and Analysis');
  assert.deepEqual(controlChanges.items, [
    'Models is now Control. Restart BloomGauge, Restart Darkbloom and Test my Mac are at the top of Control → Now, on your phone too.',
    'Control → Now shows each model switch step by step, and says why one failed.',
    'History is now Analysis. It opens on Compare by load: pay per warm hour for each model at each level of demand.',
    'The full list is in More → Help → What’s new.',
  ]);
  for (const line of controlChanges.items) {
    assert.ok(line.length <= 140, line);
    // Case-sensitive on purpose: "Restart Darkbloom" is a button name, the lowercase command is not.
    assert.doesNotMatch(line, /\$|Bloomkeeper|Terminal|darkbloom |Optimizer|[—–]/, line);
    assert.doesNotMatch(line, /beta/i, line);
  }
  // The pointer names a place that exists: the Help screen carries the Updates part with
  // its What’s new button (components/dashboard/help-screen.tsx, update-settings.tsx).
  const help = readFileSync(new URL('../components/dashboard/help-screen.tsx', import.meta.url), 'utf8');
  assert.match(help, /<UpdateSettings embedded \/>/);
  const updates = readFileSync(new URL('../components/dashboard/update-settings.tsx', import.meta.url), 'utf8');
  assert.match(updates, /<NavRow label="What’s new" onClick=\{showNotes\} \/>/);
  // The reason it has an id of its own: while an older card is open, the release banner
  // steps aside for the card (releaseBanner 'yield'). A Mac that installed 1.59 on Oct 14 and
  // never closed its card is due this card, so it hears about Control and Analysis from it.
  const base = { localSeen: [], earlierUseHere: false };
  const mac = (seen = [], setupVersion = '1.58.0', returning = true) => ({
    available: true,
    returning,
    seen,
    setupVersion,
  });
  const stuck = mac(); // 1.59's card never closed
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: stuck }), true);
  assert.deepEqual(showPreviousChanges(stuck, []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', controlId, 'models-modes-2026-10']);
  assert.deepEqual(
    whatsChangedSections('manager', true, false, showPreviousChanges(stuck, [])),
    [paidBuildChanges, { heading: privacyHeading, items: [USE_656, GRADE_655, USAGE_652, USAGE_65, FLEET_64, PAY_63] }],
  );
  // A Mac that closed 1.59's card is due this one too (it is news to every Mac set up before 1.61).
  const closed = mac(['models-modes-2026-10']);
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: closed }), true);
  assert.deepEqual(showPreviousChanges(closed, []), ['fewer-stuck-2026-11', 'held-switch-2026-11', 'manager-use-2026-11', 'sandbox-pay-2026-11', 'one-manager-2026-10', 'cache-wait-2026-10', 'recommended-2026-10', 'shared-pay-2026-10', 'expected-pay-2026-10', 'manager-turn-on-2026-10', 'fleet-switch-2026-10', 'pay-demand-2026-10', 'new-home-2026-10', 'tour-2026-10', controlId]);
  // Closed on the phone, in this browser, or set up on 1.61: no card. A new install: none.
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: mac([controlId]) }), false);
  assert.equal(shouldShowWhatsChanged({ id: controlId, server: mac(), localSeen: [controlId], earlierUseHere: true }), false);
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: mac([], '1.61.0') }), false);
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: mac([], '1.61.0', false) }), false);
  assert.equal(shouldShowWhatsChanged({ ...base, id: controlId, server: mac([], '1.59.0', false) }), false);
  // The bundled release notes carry the same news (Release prep, Oct 16): 61 = 1.61.0, then the
  // 1.61.1 fixes lead them. The 1.61 news stays below, because the card above sends every Mac to
  // More → Help → What's new for the full list (a Mac that goes from 1.59 straight to 1.61.1
  // never saw 1.61.0's own notes).
  const notes = JSON.parse(
    readFileSync(new URL('../native/release-notes.json', import.meta.url), 'utf8'),
  );
  // 1.65.9 (Nov 25): the notice when a paying model build is missing from the Manager list
  // (#248), then a short line carrying 1.65.8's news for Macs that skip it.
  assert.equal(notes.id, 'bloom-1.65.9-beta72');
  assert.equal(notes.version, '1.65.9');
  assert.equal(notes.title, 'See when a paying model is missing from your Manager list');
  assert.equal(notes.title, paidBuildChanges.heading);
  assert.equal(notes.highlights.length, 2);
  assert.equal(notes.highlights[0].title, 'A paying model missing from your Manager list');
  assert.match(notes.highlights[0].detail, /not in your Manager list/);
  assert.equal(notes.highlights[1].title, 'Also new since 1.65.7');
  assert.match(notes.highlights[1].detail, /^From 1\.65\.8: /);
  for (const h of notes.highlights) assert.doesNotMatch(`${h.title} ${h.detail}`, /\bhome\b|earn more|uplift/i);
});
