// What this Mac's shared data feeds (lib/network-counts.ts): the reader and the words in each place.
import assert from 'node:assert/strict';
import test from 'node:test';
import {
  menubarLine,
  otherUsers,
  overviewLine,
  privacyLine,
  readNetworkCounts,
  stepTwoNote,
} from './network-counts.ts';

const counts = (over = {}) =>
  readNetworkCounts({
    feeds: 'type',
    type: [13, 12],
    chip: [22, 20],
    solid: 40,
    hours: 24,
    chipName: 'M5 Max',
    memoryGb: 128,
    sharing: true,
    selfUsed: true,
    ...over,
  });

test('reader keeps only a whole answer', () => {
  assert.deepEqual(counts().type, [13, 12]);
  assert.deepEqual(counts({ type: [null, 'x'] }).type, [null, null]);
  assert.equal(readNetworkCounts(null), null);
  assert.equal(counts({ feeds: 'other' }), null);
  assert.equal(counts({ chip: [1] }), null);
  assert.equal(counts({ chipName: 3 }), null);
});

test('other Macs leave this one out', () => {
  assert.equal(otherUsers(counts()), 11);
  assert.equal(otherUsers(counts({ selfUsed: false })), 12);
  assert.equal(otherUsers(counts({ type: [13, null] })), null);
  assert.equal(otherUsers(counts({ feeds: 'chip' })), 19);
});

test('Privacy line: live by type, live by chip, building, off', () => {
  const live = privacyLine(counts());
  assert.equal(live.state, 'live');
  assert.match(live.text, /1 of 13 M5 Max 128 GB Macs sharing/);
  assert.match(live.text, /11 other Macs used that real pay figure instead of a list-price guess/);
  assert.deepEqual(live.progress, {
    share: 13 / 40,
    label: '13 of 40 sharing Macs for a solid M5 Max 128 GB figure',
  });
  const chip = privacyLine(counts({ feeds: 'chip', type: [null, null] }));
  assert.match(chip.text, /^There is no M5 Max 128 GB figure right now, so this Mac feeds the M5 Max figure, shared by 22 Macs/);
  assert.equal(chip.progress, null);
  const building = privacyLine(counts({ feeds: null, chip: [null, null] }));
  assert.equal(building.state, 'building');
  assert.equal(building.text, 'There is no shared M5 Max pay figure right now. This Mac’s paid hours count toward one.');
  assert.match(privacyLine(counts({ feeds: null })).text, /^22 M5 Max Macs share paid hours, but there is no/);
  assert.equal(privacyLine(counts({ sharing: false })), null);
  assert.equal(privacyLine(null), null);
});

test('no earnings claims anywhere', () => {
  const all = [
    privacyLine(counts()).text,
    overviewLine(counts()),
    stepTwoNote(counts(), 'using'),
    stepTwoNote(counts({ feeds: null }), 'missing'),
    menubarLine(counts()),
  ].join(' ');
  assert.doesNotMatch(all, /earn more|more money|boost|increase/i);
});

test('Overview, step 2 and menu bar lines', () => {
  assert.equal(
    overviewLine(counts()),
    '13 M5 Max 128 GB Macs share pay hours, this one included. 11 Macs used that figure in the last day.',
  );
  assert.match(overviewLine(counts({ feeds: null })), /No shared M5 Max pay figure right now/);
  assert.equal(overviewLine(counts({ sharing: false })), null);
  assert.equal(
    stepTwoNote(counts(), 'using'),
    '13 M5 Max 128 GB Macs shared paid hours in the last day, on all models. Sharing is what makes this step possible.',
  );
  assert.match(stepTwoNote(counts({ feeds: null }), 'missing'), /^No M5 Max Mac shared real pay on it lately/);
  // No floor in the words: groups of any size can set a figure (#201).
  assert.doesNotMatch(JSON.stringify([privacyLine(counts({ feeds: null, chip: [null, null] })).text, overviewLine(counts({ feeds: null })), stepTwoNote(counts({ feeds: null }), 'missing')]), /3 on one model|[Ff]ewer than 3 .*figure/);
  assert.equal(stepTwoNote(counts(), 'missing'), null); // missing for another reason
  assert.equal(stepTwoNote(counts(), 'below'), null);
  assert.equal(stepTwoNote(counts({ sharing: false }), 'using') !== null, true); // shown with sharing off
  assert.equal(menubarLine(counts()), 'Shared pay: 13 M5 Max 128 GB Macs · used by 11 others in 24 h');
  assert.equal(menubarLine(counts({ type: [null, null] })), 'Shared pay: M5 Max 128 GB');
  assert.equal(menubarLine(counts({ feeds: null })), 'Shared pay: no M5 Max figure yet');
});
