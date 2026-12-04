import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  BASE_REWARD_NOTICE_27,
  CARD_AGAIN_SECONDS,
  NEW_SETUP_REQUIRES_27,
  baseNoticeKind,
  baseOutsideFromHealth,
  appAttestSentence,
  card,
  cardDue,
  existingSetupLine,
  outlookBaseLine,
  statusSentence,
  majorOf,
  readBaseOutside,
  readDismissedAt,
  statusNotice,
  statusReason,
} from './macos27.ts';
import {
  MACOS27_REQUIREMENT,
  MACOS27_UPDATE_FIRST,
  macRequirements,
  newProviderMinMacOS,
} from './setup-requirements.ts';
import { setupFlow } from './setup-flow.ts';
import {
  keepEarningCopy,
  keepLoadedDetailFor,
  updateFirst,
  updateFirstNote,
  updateFirstNoteFor,
} from './setup-defaults.ts';
import { darkbloomChecklist, macosStepDetail } from './darkbloom-setup.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const NOW = 1_791_400_000; // Wed Oct 7 2026
const DAY = 86400;

// ---- the switches ------------------------------------------------------------------------

test('the switches: new setup needs 27 (Andrew, Oct 7 11:52), the base-reward notice off; the native mirror agrees', () => {
  assert.equal(NEW_SETUP_REQUIRES_27, true);
  assert.equal(BASE_REWARD_NOTICE_27, false);
  const native = read('../native/macos27.py');
  assert.match(native, /^BASE_REWARD_NOTICE_27 = False$/m);
  // One definition each: nothing else declares a switch of its own.
  const ts = read('./macos27.ts');
  assert.equal(ts.match(/export const NEW_SETUP_REQUIRES_27 = /g)?.length, 1);
  assert.equal(ts.match(/export const BASE_REWARD_NOTICE_27 = /g)?.length, 1);
  // The menu bar's words are the page's.
  assert.match(native, new RegExp(`STATUS_REASON = '${statusReason}'`));
});

// ---- new providers: the setup check ------------------------------------------------------

const mac = (macOS, over = {}) => ({
  architecture: 'arm64',
  chip: 'Apple M4 Max',
  macOS,
  memoryGB: 64,
  darkbloomInstalled: false,
  ...over,
});
const macosRow = (r) => r.rows.find((row) => row.id === 'macos');

test('switch off: today’s macOS rule (26 works, 27 recommended), no chip', () => {
  const off = macRequirements(mac('26.5'));
  assert.equal(macosRow(off).status, 'warn');
  assert.equal(off.softwareUpdate, 'recommended');
  assert.equal(off.canEarn, true);
  assert.equal(macosRow(off).need, undefined);
  assert.match(macosRow(off).detail, /^Gets paid requests for now, but no base reward below macOS 27\./);
  assert.deepEqual(macRequirements(mac('26.5'), { requires27: false }), off);
  assert.equal(macosRow(macRequirements(mac('25.4'))).status, 'bad');
  assert.equal(macRequirements(mac('25.4')).canEarn, false);
  assert.equal(newProviderMinMacOS(false), 26);
  assert.equal(updateFirstNoteFor(false), updateFirstNote);
  assert.equal(macosStepDetail(false), darkbloomChecklist({ installed: false, signedIn: false, started: false, modelDownloaded: false, approved: false }, null, true)[0].detail);
});

test('switch on: a new provider on macOS 26 or lower updates first; 27 passes; unknown waits', () => {
  const on = (version, over) =>
    macRequirements(mac(version, over), { requires27: true });
  assert.equal(newProviderMinMacOS(true), 27);
  for (const version of ['26.5', '26', '15.7.1', '14.0']) {
    const r = on(version);
    assert.equal(macosRow(r).status, 'bad', version);
    assert.equal(
      macosRow(r).detail,
      'Update to macOS 27 first. Darkbloom only sends work to new Macs on macOS 27 or later.',
    );
    assert.equal(macosRow(r).title, `macOS ${version}`);
    assert.equal(macosRow(r).need, 'macOS 27 or later');
    assert.equal(r.softwareUpdate, 'required');
    // The update fixes it: the chooser stays ("Watch my other Macs" too), and in flow B
    // Software Update is the main button, before anything downloads.
    assert.equal(r.canEarn, true);
    assert.equal(setupFlow({ darkbloomInstalled: false, canEarn: r.canEarn }), 'chooser');
    assert.equal(updateFirst(r.softwareUpdate, false), true);
  }
  assert.equal(MACOS27_UPDATE_FIRST, macosRow(on('26.5')).detail);
  assert.equal(MACOS27_REQUIREMENT, 'macOS 27 or later');
  // macOS 27 or later: good, nothing to update, BloomGauge can set Darkbloom up itself.
  for (const version of ['27.0', '27', '28.1']) {
    const r = on(version);
    assert.equal(macosRow(r).status, 'good', version);
    assert.equal(r.softwareUpdate, null);
    assert.equal(r.canEarn, true);
    assert.equal(macosRow(r).need, 'macOS 27 or later');
  }
  // Unknown: checking, never blocked.
  for (const version of [null, undefined, '', 'twenty-seven', '27.x']) {
    const r = on(version);
    assert.equal(macosRow(r).status, 'unknown', String(version));
    assert.equal(macosRow(r).detail, 'Checking macOS…');
    assert.equal(r.softwareUpdate, null);
    assert.equal(r.canEarn, true);
  }
  // The other checks still decide: an Intel Mac or one under 48 GB can't earn, update or not.
  assert.equal(on('26.5', { architecture: 'x86_64' }).canEarn, false);
  assert.equal(on('26.5', { memoryGB: 32 }).canEarn, false);
  assert.equal(
    setupFlow({ darkbloomInstalled: false, canEarn: on('26.5', { memoryGB: 32 }).canEarn }),
    'viewer',
  );
  // The footnote and the setup card drop the device-management profile line.
  assert.doesNotMatch(updateFirstNoteFor(true), /profile|device-management/);
  const rows = darkbloomChecklist(
    { installed: false, signedIn: false, started: false, modelDownloaded: false, approved: false },
    null,
    true,
    true,
  );
  assert.equal(rows[0].title, 'Update to macOS 27 first');
  assert.equal(
    rows[0].detail,
    'Darkbloom only sends work to new Macs on macOS 27 or later. BloomGauge opens again after the restart.',
  );
  assert.doesNotMatch(rows[0].detail, /profile|device-management|password/);
});

test('below macOS 27 setup never points at a command: BloomGauge sets Darkbloom up after the update', async () => {
  const { darkbloomCheck } = await import('./setup-defaults.ts');
  const row = darkbloomCheck({
    installed: false,
    online: false,
    loginPresent: false,
    earningsConnected: false,
    afterUpdate: true,
  });
  assert.equal(
    row.detail,
    'Not installed yet. BloomGauge sets it up for you after the macOS update.',
  );
  assert.match(
    read('../components/dashboard/first-launch.tsx'),
    /afterUpdate: primaryUpdate,/,
  );
});

test('switch on: a Mac that already has Darkbloom keeps today’s rule (new providers only)', () => {
  const installed = (version) =>
    macRequirements(mac(version, { darkbloomInstalled: true }), { requires27: true });
  const r = installed('26.5');
  assert.deepEqual(r, macRequirements(mac('26.5', { darkbloomInstalled: true })));
  assert.equal(macosRow(r).status, 'warn');
  assert.equal(r.softwareUpdate, 'recommended');
  assert.equal(macosRow(r).need, undefined);
  // Flow A is not sent to Software Update: its one press opens the dashboard.
  assert.equal(updateFirst(r.softwareUpdate, true), false);
  assert.equal(setupFlow({ darkbloomInstalled: true, canEarn: r.canEarn }), 'existing');
});

test('the setup screens pass the new-setup switch', () => {
  const first = read('../components/dashboard/first-launch.tsx');
  assert.match(
    first,
    /macRequirements\(\s*\{[\s\S]*?darkbloomInstalled: data\.providerInstalled,\s*\},\s*\{ requires27: NEW_SETUP_REQUIRES_27 \},\s*\)/,
  );
  assert.match(first, /updateFirstNoteFor\(NEW_SETUP_REQUIRES_27\)/);
  // The requirement chip is drawn beside the check's title.
  assert.match(first, /need=\{row\.need\}/);
  assert.match(first, /\{need && <span className="setup-need">\{need\}<\/span>\}/);
  // "Watch my other Macs" stays on the chooser.
  assert.match(first, /<strong>\{chooserViewer\.title\}<\/strong>/);
  const card = read('../components/dashboard/darkbloom-setup.tsx');
  assert.match(
    card,
    /darkbloomChecklist\(\s*setup\.steps,\s*setup\.model,\s*updateFirst,\s*NEW_SETUP_REQUIRES_27,\s*\)/,
  );
});

// ---- existing providers: Guardian's code ------------------------------------------------

test('verdict.outside is read defensively', () => {
  assert.deepEqual(
    readBaseOutside({ code: 'base-macos27', macOS: '26.5', since: 100, words: 'W' }),
    { code: 'base-macos27', words: 'W', since: 100, version: '26.5', major: 26 },
  );
  // `reason` (beta 54's name), `version` / `osVersion` / `osMajor` / `major`. The first of
  // code, reason that names a base cause, as native/macos27.py reads it.
  assert.equal(readBaseOutside({ reason: 'base-macos27' }).code, 'base-macos27');
  assert.equal(readBaseOutside({ code: 'outside', reason: 'base-macos27' }).code, 'base-macos27');
  assert.equal(readBaseOutside({ code: 'base-app-attest', reason: 'base-macos27' }).code, 'base-app-attest');
  assert.equal(readBaseOutside({ code: 'base-macos27', version: '15.7.1' }).major, 15);
  assert.equal(readBaseOutside({ code: 'base-macos27', osVersion: '26.0' }).major, 26);
  assert.equal(readBaseOutside({ code: 'base-macos27', osMajor: 26 }).major, 26);
  assert.equal(readBaseOutside({ code: 'base-macos27', major: 25 }).version, null);
  assert.equal(readBaseOutside({ code: 'base-app-attest', macOS: '27.1' }).code, 'base-app-attest');
  for (const odd of [
    null,
    undefined,
    'base-macos27',
    [],
    {},
    { code: 'openrouter' },
    { reason: 'drought' },
    { code: 'BASE-MACOS27' },
    { code: 7 },
  ])
    assert.equal(readBaseOutside(odd), null, JSON.stringify(odd));
  const junk = readBaseOutside({ code: 'base-macos27', macOS: 'Tahoe', words: 5, since: 'x' });
  assert.deepEqual(junk, { code: 'base-macos27', words: null, since: null, version: null, major: null });
  assert.equal(majorOf('26.5.1'), 26);
  assert.equal(majorOf(27), 27);
  assert.equal(majorOf(26.5), null);
  assert.equal(majorOf('27.x'), null);
  // A whole /api/guardian/health reply.
  assert.equal(
    baseOutsideFromHealth({ verdict: { code: 'earning', outside: { code: 'base-macos27' } } }).code,
    'base-macos27',
  );
  assert.equal(baseOutsideFromHealth({ verdict: { outside: null } }), null);
  assert.equal(baseOutsideFromHealth(null), null);
});

test('the notice: switch on AND Guardian says so; macOS 26 vs 27 vs unknown', () => {
  const below = readBaseOutside({ code: 'base-macos27', macOS: '26.5' });
  const noVersion = readBaseOutside({ code: 'base-macos27' });
  const attest = readBaseOutside({ code: 'base-app-attest', macOS: '27.1', words: 'Finish App Attest.' });
  // Off (the default): nothing, whatever Guardian says.
  assert.equal(baseNoticeKind(below), null);
  assert.equal(baseNoticeKind(below, { enabled: false }), null);
  assert.equal(statusNotice(below), null);
  // On, without Guardian's code: nothing (the OS version alone never shows it).
  assert.equal(baseNoticeKind(null, { enabled: true, localMajor: 26 }), null);
  // On: macOS 26 (Guardian's or this Mac's), or unknown.
  assert.equal(baseNoticeKind(below, { enabled: true }), 'macos27');
  assert.equal(baseNoticeKind(noVersion, { enabled: true }), 'macos27');
  assert.equal(baseNoticeKind(noVersion, { enabled: true, localMajor: 26 }), 'macos27');
  assert.equal(baseNoticeKind(noVersion, { enabled: true, localMajor: null }), 'macos27');
  // macOS 27 contradicts it (Guardian's version, or this Mac's as setup read it).
  assert.equal(baseNoticeKind(readBaseOutside({ code: 'base-macos27', macOS: '27.0' }), { enabled: true }), null);
  assert.equal(baseNoticeKind(noVersion, { enabled: true, localMajor: 27 }), null);
  // App Attest: its own kind (Guardian's words, never the macOS card).
  assert.equal(baseNoticeKind(attest, { enabled: true }), 'app-attest');
  assert.deepEqual(statusNotice(below, { enabled: true }), {
    kind: 'macos27',
    reason: 'no base reward below macOS 27',
    summary:
      'Darkbloom now pays base rewards only on macOS 27 or later. Request pay continues. This is Darkbloom’s rule, not BloomGauge.',
  });
  assert.deepEqual(statusNotice(attest, { enabled: true }), {
    kind: 'app-attest',
    reason: 'no base reward',
    summary: 'Finish App Attest.',
  });
});

test('BK Onboarding’s words, plain and without Terminal', () => {
  // App Attest can fail from the Mac's own settings: never "Darkbloom's side" (nightly check Oct 8).
  assert.equal(
    appAttestSentence,
    'Darkbloom isn’t paying this Mac base rewards right now: it hasn’t confirmed this Mac’s App Attest check. Request pay continues. Not BloomGauge.',
  );
  assert.doesNotMatch(appAttestSentence, /Darkbloom’s side|Darkbloom's side/);
  assert.equal(
    existingSetupLine,
    'Darkbloom pays base rewards only on macOS 27 or later. Request pay continues.',
  );
  assert.equal(statusReason, 'no base reward below macOS 27');
  assert.equal(card.title, 'Update to macOS 27 to get base rewards again.');
  assert.equal(
    card.body,
    'Darkbloom now pays base rewards only on macOS 27 or later. Request pay is unchanged.',
  );
  assert.equal(card.later, 'Not now');
  // Every string a person reads: no Terminal, no commands, BloomGauge by name.
  const said = [
    existingSetupLine,
    statusReason,
    statusSentence,
    appAttestSentence,
    outlookBaseLine,
    MACOS27_UPDATE_FIRST,
    MACOS27_REQUIREMENT,
    updateFirstNoteFor(true),
    macosStepDetail(true),
    keepLoadedDetailFor(true),
    ...Object.values(card),
  ];
  for (const text of said) {
    assert.doesNotMatch(text, /Terminal|sudo|`|optimizer|Bloomkeeper/i, text);
    assert.doesNotMatch(text, /\bdarkbloom [a-z]/, text); // a command, lower case
    assert.ok(text.length < 160, text);
  }
  const all = [
    read('./macos27.ts'),
    read('../components/dashboard/macos27.tsx'),
    read('../native/macos27.py'),
  ].join('\n');
  assert.doesNotMatch(all, /optimizer|Bloomkeeper/i);
  // Keep my model loaded says the base reward needs macOS 27 once the notice is on.
  assert.equal(keepLoadedDetailFor(false), keepEarningCopy.keepLoaded.detail);
  assert.match(keepLoadedDetailFor(true), /on macOS 27 or later/);
  assert.match(
    read('../components/dashboard/first-launch.tsx'),
    /keepLoadedDetailFor\(BASE_REWARD_NOTICE_27\)/,
  );
});

// ---- Overview's weekly card --------------------------------------------------------------

test('the card comes back a week after Not now', () => {
  assert.equal(CARD_AGAIN_SECONDS, 7 * DAY);
  assert.equal(cardDue(null, NOW), true);
  assert.equal(cardDue(NOW - 60, NOW), false);
  assert.equal(cardDue(NOW - 6 * DAY, NOW), false);
  assert.equal(cardDue(NOW - 7 * DAY + 1, NOW), false);
  assert.equal(cardDue(NOW - 7 * DAY, NOW), true);
  assert.equal(cardDue(NOW - 30 * DAY, NOW), true);
  // A press dated well ahead of this clock (the clock moved back) doesn't hide it for good.
  assert.equal(cardDue(NOW + 2 * DAY, NOW), true);
  assert.equal(cardDue(NOW + 60, NOW), false);
  // What localStorage holds.
  assert.equal(readDismissedAt(String(NOW)), NOW);
  for (const raw of [null, undefined, '', 'yesterday', '-5', '0', 'NaN'])
    assert.equal(readDismissedAt(raw), null, String(raw));
});

test('the card and the setup line: wiring', () => {
  const tsx = read('../components/dashboard/macos27.tsx');
  // No request at all with the switch off.
  assert.match(tsx, /if \(!enabled \|\| !active \|\| !visible\) return;/);
  assert.match(tsx, /return enabled \? outside : null;/);
  // The card: only for 'base-macos27' (never App Attest), weekly, an attention card.
  assert.match(tsx, /baseNoticeKind\(outside\) === 'macos27' &&\s*cardDue\(dismissedAt, now\)/);
  assert.match(tsx, /useOverviewCard\('macos27-base-reward', shown\)/);
  assert.match(tsx, /localStorage\.setItem\(CARD_DISMISSED_KEY, String\(at\)\)/);
  assert.match(tsx, /<SoftwareUpdate tone="card" \/>/);
  assert.match(tsx, /\{card\.later\}/);
  // On Overview, after Guardian's line.
  const page = read('../app/page.tsx');
  assert.match(page, /<MacOS27Card\s+active=\{navigation\.screen === 'overview' && !paused\}\s*\/>/);
  assert.ok(page.indexOf('<GuardianCallout') < page.indexOf('<MacOS27Card'));
  // Flow A only: inside the existing provider's screen, never in flow B or the viewer.
  const first = read('../components/dashboard/first-launch.tsx');
  const a = first.slice(
    first.indexOf("flow === 'existing' ? ("),
    first.indexOf("flow === 'new' ? ("),
  );
  assert.match(a, /<BaseRewardSetupLine active=\{setupOpen\} macOS=\{data\.macOS\} \/>/);
  assert.equal(first.match(/<BaseRewardSetupLine/g).length, 1);
  // The button alone: the line "Update from System Settings…" would only repeat it.
  assert.match(tsx, /<p>\{existingSetupLine\}<\/p>\s*<SoftwareUpdate lead=\{false\} \/>/);
  assert.match(
    read('../components/dashboard/software-update.tsx'),
    /\{tone === 'inline' && lead && \(/,
  );
  // Both day estimates drop future base rewards on such a Mac.
  for (const file of ['daily-earnings.tsx', 'pulse-day-outlook.tsx']) {
    const src = read(`../components/dashboard/${file}`);
    assert.match(src, /baseNoticeKind\(useBaseOutside\([^)]*\)\) === 'macos27'/, file);
    assert.match(src, /paused,\s*noBase,\s*\);/, file);
  }
});
