import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  appTitle,
  shortVersion,
  buildName,
  releaseBanner,
  releaseNoticeCopy,
  shownVersion,
  validReleaseNotes,
} from './release-notes.ts';

const release = {
  id: 'r-1.36.64',
  version: '1.36.64',
  title: 'Faster sign-in pick-up',
  highlights: [{ title: 'Sign-in', detail: 'Noticed within seconds.' }],
};
const notes = (extra = {}) => ({
  installedVersion: '1.36.64',
  release,
  ...extra,
});
const base = { seen: [], enabled: true, whatsChangedDue: false };

test('an existing user updating sees the banner', () => {
  assert.equal(releaseBanner({ ...base, notes: notes() }), 'show');
  assert.equal(
    releaseBanner({ ...base, notes: notes({ newInstall: false }) }),
    'show',
  );
});

test('a brand-new install gets no What’s new banner', () => {
  assert.equal(
    releaseBanner({ ...base, notes: notes({ newInstall: true }) }),
    'hide',
  );
  // Even with the What's changed card due, nothing is marked seen for a new install.
  assert.equal(
    releaseBanner({
      ...base,
      whatsChangedDue: true,
      notes: notes({ newInstall: true }),
    }),
    'hide',
  );
});

test('never both: the banner steps aside for the What’s changed card', () => {
  assert.equal(
    releaseBanner({ ...base, whatsChangedDue: true, notes: notes() }),
    'yield',
  );
});

test('seen, turned off, or no notes: nothing', () => {
  assert.equal(
    releaseBanner({ ...base, seen: [release.id], notes: notes() }),
    'hide',
  );
  assert.equal(
    releaseBanner({ ...base, enabled: false, notes: notes() }),
    'hide',
  );
  assert.equal(
    releaseBanner({
      ...base,
      notes: { installedVersion: '1.36.64', release: null },
    }),
    'hide',
  );
  assert.equal(releaseBanner({ ...base, notes: null }), 'hide');
});

test('newInstall is optional but must be a boolean', () => {
  assert.equal(validReleaseNotes(notes()), true);
  assert.equal(validReleaseNotes(notes({ newInstall: true })), true);
  assert.equal(validReleaseNotes(notes({ newInstall: 'yes' })), false);
});

// Slack, Oct 1: "What's new in BloomGauge 1.36.63" didn't say that this is the version
// running, or what "Review changes" referred to. Andrew, Oct 9: from 58 one version convention,
// "BloomGauge 1.58", never "Beta N".
test('a build names its version, says it is on this Mac and what the button opens; no beta number', () => {
  const copy = releaseNoticeCopy(notes({ beta: 45 }));
  assert.equal(copy.heading, 'What’s new in BloomGauge 1.36.64');
  assert.equal(copy.summary, 'Now on this Mac: Faster sign-in pick-up');
  assert.equal(copy.button, 'See what changed in 1.36.64');
  assert.doesNotMatch(JSON.stringify(copy), /Review changes|Beta/);
  assert.equal(appTitle(notes({ beta: 45 })), 'BloomGauge 1.36.64');
  const v58 = { ...notes(), installedVersion: '1.58.0' };
  assert.equal(appTitle(v58), 'BloomGauge 1.58');
  assert.equal(releaseNoticeCopy(v58).heading, 'What’s new in BloomGauge 1.58');
  assert.equal(releaseNoticeCopy(v58).button, 'See what changed in 1.58');
  assert.equal(appTitle({ ...v58, installedVersion: '1.58.1' }), 'BloomGauge 1.58.1');
  assert.equal(shortVersion('1.59.0'), '1.59');
  assert.deepEqual(buildName(notes({ beta: 45 })), {
    version: '1.36.64',
    beta: 45,
  });
});

test('personal and source builds show the version alone', () => {
  // A personal build: same notes, no beta number from the collector.
  assert.deepEqual(releaseNoticeCopy(notes()), {
    heading: 'What’s new in BloomGauge 1.36.64',
    summary: 'Now on this Mac: Faster sign-in pick-up',
    button: 'See what changed in 1.36.64',
  });
  assert.equal(appTitle(notes()), 'BloomGauge 1.36.64');
  // Opened from Help on a build without bundled notes: still names the build.
  assert.deepEqual(
    releaseNoticeCopy({ installedVersion: '1.36.64', beta: 45, release: null }),
    {
      heading: 'What’s new in BloomGauge 1.36.64',
      summary: null,
      button: 'See what changed in 1.36.64',
    },
  );
  // A run from source, or notes still loading.
  for (const value of [
    { installedVersion: 'development', release: null },
    { installedVersion: 'unknown', beta: 45, release: null },
    null,
  ]) {
    assert.deepEqual(releaseNoticeCopy(value), {
      heading: 'What’s new in BloomGauge',
      summary: null,
      button: 'See what changed',
    });
    assert.equal(appTitle(value), 'BloomGauge');
  }
  // Help & feedback before the notes load: the Mac app's own version.
  assert.equal(appTitle(null, '1.36.64'), 'BloomGauge 1.36.64');
  for (const bad of ['1.36', '1.36.64 ', 'v1.36.64', '', null, 136])
    assert.equal(shownVersion(bad), null);
  assert.equal(shownVersion('1.36.64'), '1.36.64');
});

test('the beta number is a small whole number when present', () => {
  assert.equal(validReleaseNotes(notes({ beta: 45 })), true);
  for (const beta of [0, -1, 1.5, '45', 10000, null])
    assert.equal(validReleaseNotes(notes({ beta })), false, String(beta));
});

test('the card and Help & feedback use these names; no "Review changes"', () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
  const card = read('../components/dashboard/release-notes.tsx');
  assert.match(card, /releaseNoticeCopy\(data\)/);
  assert.match(card, /\{copy\.heading\}/);
  assert.match(card, /\{copy\.button\}/);
  assert.doesNotMatch(card, /Review changes/);
  const help = read('../components/dashboard/update-settings.tsx');
  assert.match(help, /appTitle\(notes, state\.installedVersion\)/);
});
