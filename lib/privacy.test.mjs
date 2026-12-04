// More → Settings → Privacy (beta 56; Andrew, Tue Oct 6 19:4x–20:2x): every data switch in one
// place, one line each, in his order and words; old homes keep a one-line link; Stay in touch
// is gone from the app.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

// The bundler's resolution: extensionless .ts imports between lib files.
const libRoot = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(libRoot.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const {
  OFFLINE_NOTICES_TARGET,
  PRIVACY_NOTICE_URL,
  PRIVACY_PLACE,
  PRIVACY_TARGET,
  privacyLead,
  privacyLeadFor,
  privacyLeadWithoutOffline,
  privacyRow,
  privacyRows,
  privacyTitle,
} = await import('./privacy.ts');
const { featureCountsCopy } = await import('./feature-counts.ts');
const { setupCountsCopy } = await import('./setup-counts.ts');
const { activityCopy } = await import('./activity-sharing.ts');

const root = new URL('../', import.meta.url);
const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
/** The code without its comments: what a person can read. */
const words = (file) =>
  read(file)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/\s\/\/ .*$/gm, '');

test('one section, six rows in Andrew’s order, one line each, his words', () => {
  assert.equal(privacyTitle, 'Privacy');
  assert.equal(
    privacyLead,
    'Apart from detailed usage data, beta usage reporting and phone offline notices, everything here is anonymous. All of it is optional, and BloomGauge works the same with it off.',
  );
  assert.deepEqual(
    privacyRows.map((row) => [row.id, row.title]),
    [
      ['usage-data', 'Share anonymous usage data'],
      ['detailed-usage', 'Share detailed usage data'],
      ['setup-counts', 'Send anonymous setup counts'],
      ['auto-reports', 'Send problem reports automatically'],
      ['beta-usage', 'Share beta usage reports'],
      ['offline-notices', 'Offline notices'],
    ],
  );
  // The same names as the switches had before and the setup screen uses.
  assert.equal(privacyRow('usage-data').title, featureCountsCopy.title);
  assert.equal(privacyRow('usage-data').line, featureCountsCopy.more);
  assert.equal(privacyRow('setup-counts').title, setupCountsCopy.title);
  // Detailed usage data: the switch's own words (lib/activity-sharing.ts), and never "anonymous"
  // (Andrew, Oct 27: pseudonymous).
  assert.equal(privacyRow('detailed-usage').title, activityCopy.title);
  assert.equal(privacyRow('detailed-usage').line, activityCopy.line);
  for (const text of Object.values(activityCopy))
    assert.doesNotMatch(text.replace("pseudonymous, not anonymous", ""), /\banonymous\b/i);
  assert.equal(
    privacyRow('beta-usage').line,
    'A summary a few times a day with a random ID: app version, Mac type, memory range and which parts of the app you used. Off unless you turn it on.',
  );
  // The words match how often it is sent: every 6 hours, not once a day (adversary, Oct 6).
  assert.match(
    read('native/usage_reporting.py'),
    /^REPORT_INTERVAL = 6 \* 60 \* 60$/m,
  );
  assert.doesNotMatch(privacyRow('beta-usage').line, /daily/i);
  assert.equal(
    privacyRow('offline-notices').line,
    'A check-in with a random ID so we can tell you when this Mac goes offline.',
  );
  assert.equal(
    privacyRow('setup-counts').line,
    'A few one-time counts that show where setup gets stuck. New installs only.',
  );
  assert.equal(
    privacyRow('auto-reports').line,
    'Sends the short report without asking each time. Never earnings, account or logs.',
  );
  // Anonymous usage data never lists what is counted (Andrew, Oct 2–3): its line is the Learn
  // more link and the developer's note, as before.
  for (const row of privacyRows)
    assert.doesNotMatch(
      row.line,
      /screens and (key )?buttons|every (button|move|click)|\btrack|feature counts|Terminal|alarm/i,
      row.id,
    );
  // A build without offline notices names only what it has.
  assert.equal(privacyLeadFor(true), privacyLead);
  assert.equal(privacyLeadFor(false), privacyLeadWithoutOffline);
  assert.doesNotMatch(privacyLeadWithoutOffline, /offline/i);
  assert.equal(PRIVACY_PLACE, 'More → Settings → Privacy');
  assert.equal(PRIVACY_TARGET, 'settings#privacy');
  // Pass 2: Notifications are on More › Settings too, so the row opens its fold there.
  assert.equal(OFFLINE_NOTICES_TARGET, 'settings#offline-notices');
  // The Mac app opens the privacy notice in the browser (native/App.swift isBloomHelpLink).
  assert.equal(PRIVACY_NOTICE_URL, 'https://bloomgauge.io/privacy');
  assert.match(read('native/App.swift'), /"\/privacy"/);
});

test('wired in: Settings shows the section; each row is its old switch, same endpoint', () => {
  const settings = read('components/dashboard/settings-screen.tsx');
  assert.match(settings, /<PrivacySettings \/>/);
  assert.doesNotMatch(
    settings,
    /<SetupCountsSetting \/>|<FeatureCountsSetting \/>/,
  );
  const privacy = read('components/dashboard/privacy-settings.tsx');
  assert.match(privacy, /id="privacy"/);
  assert.match(
    privacy,
    /<div className="privacy-rows">\s*<FeatureCountsSetting \/>\s*<ActivitySharingSetting \/>\s*<SetupCountsSetting \/>\s*<AutoSendSetting \/>\s*<BetaUsageSetting \/>\s*\{OfflineNoticesRow && <OfflineNoticesRow onMissing=\{offlineMissing\} \/>\}\s*<\/div>/,
  );
  // The lead follows the row's own condition (adversary, Oct 6): the build has the row and
  // its route didn't answer 404; a 404 hides the row and the lead stops naming the notices.
  assert.match(privacy, /\{privacyLeadFor\(offlineShown\)\}/);
  assert.match(
    privacy,
    /useState\(OfflineNoticesRow !== null\);\s*const offlineMissing = useCallback\(\(\) => setOfflineShown\(false\), \[\]\);/,
  );
  assert.match(
    read('components/dashboard/optional-parts.tsx'),
    /OfflineNoticesRow: ComponentType<\{ onMissing\?: \(\) => void \}>;/,
  );
  // Same endpoints as before: /api/support/auto, /api/setup-counts, /api/usage.
  assert.match(privacy, /writeAutoSend\(next, AbortSignal\.timeout\(10000\)\)/);
  assert.match(privacy, /sendSetupCounts\(\{ action: 'set', on \}\)/);
  const beta = read('components/dashboard/usage-sharing.tsx');
  const row = beta.slice(beta.indexOf('export function BetaUsageSetting'));
  assert.match(row, /change\(\{ action: 'consent', enabled: event\.target\.checked \}\)/);
  assert.match(beta, /fetch\('\/api\/usage'/);
  // Off still deletes, and a pending deletion can be retried; the phone changes nothing.
  assert.match(row, /action: 'retry-delete'/);
  assert.match(row, /Change this in BloomGauge on your Mac\./);
  assert.match(row, /status\.localOnly \|\|/);
  // The invitation stays as it is today, pointing to the new home.
  assert.match(beta, /export function UsageInvitation/);
  assert.doesNotMatch(beta, /More → Help → About/);
  assert.match(beta, /\$\{PRIVACY_PLACE\}/);
  // Every switch says "role=switch" and keeps its own label.
  for (const file of [
    'components/dashboard/privacy-settings.tsx',
    'components/dashboard/usage-sharing.tsx',
    'components/dashboard/feature-counts.tsx',
  ])
    assert.match(read(file), /role="switch"/, file);
});

test('offline notices: Guardian’s row says on or off and opens Notifications', () => {
  const parts = read('components/dashboard/optional-parts.tsx');
  assert.match(
    parts,
    /export const OfflineNoticesRow = part<\{ onMissing\?: \(\) => void \}>\(\s*'guardian-outside-alarm',\s*'OfflineNoticesRow',\s*\);/,
  );
  // Shared code never imports the private lib/guardian-* modules.
  for (const file of [
    'components/dashboard/privacy-settings.tsx',
    'components/dashboard/privacy-link.tsx',
    'lib/privacy.ts',
  ])
    assert.doesNotMatch(read(file), /guardian-/, file);
  const notifications = read('components/dashboard/notification-settings.tsx');
  assert.match(notifications, /id="notifications"/);
  assert.match(notifications, /useRequestedSection\('notifications'\)/);
  const guardian = 'components/dashboard/guardian-outside-alarm.tsx';
  if (fs.existsSync(new URL(guardian, root))) {
    const card = read(guardian);
    const row = card.slice(card.indexOf('export function OfflineNoticesRow'));
    assert.match(row, /privacyRow\('offline-notices'\)/);
    assert.match(row, /navigate\(OFFLINE_NOTICES_TARGET\)/);
    // A 404 hides the row and tells the section, whose lead then drops offline notices.
    assert.match(
      row,
      /if \('view' in value\) setView\(value\.view\);\s*else \{\s*setMissing\(true\);\s*onMissing\?\.\(\);\s*\}/,
    );
    assert.match(row, /if \(missing\) return null;/);
    // Pass 2: the card and Privacy are on the same screen (More › Settings), so the card's
    // "Privacy switches are in…" pointer went, as Help's did.
    assert.doesNotMatch(card, /PrivacyMovedLink/);
    assert.match(
      read('components/dashboard/guardian-parts.ts'),
      /OfflineNoticesRow,\n\} satisfies Parts;/,
    );
  }
});

test('Help has no privacy pointer and no switches of its own; no duplicate switches', () => {
  // 1.62 redesign (spec, More › Help): the two "Privacy switches are in…" pointers are cut;
  // every switch is in More › Settings › Privacy, next to Help on the More hub.
  for (const file of [
    'components/dashboard/help-screen.tsx',
    'components/dashboard/about-bloom.tsx',
  ])
    assert.doesNotMatch(read(file), /PrivacyMovedLink|PRIVACY_TARGET/, file);
  for (const file of [
    'components/dashboard/help-screen.tsx',
    'components/dashboard/about-bloom.tsx',
  ]) {
    const text = read(file);
    assert.doesNotMatch(
      text,
      /<(UsageSharing|BetaUsageSetting|AutoSendSetting|SetupCountsSetting|FeatureCountsSetting|ContactOptIn)\b/,
      file,
    );
  }
  assert.doesNotMatch(
    read('components/dashboard/support-diagnostics.tsx'),
    /AutoSendSetting|SetupCountsSetting|type="checkbox"[\s\S]*Send problem reports/,
  );
  // Each switch is defined once, in one file.
  const sources = fs
    .readdirSync(new URL('components/dashboard/', root))
    .filter((file) => file.endsWith('.tsx'))
    .map((file) => read('components/dashboard/' + file))
    .join('\n');
  for (const name of [
    'AutoSendSetting',
    'SetupCountsSetting',
    'FeatureCountsSetting',
    'BetaUsageSetting',
  ])
    assert.equal(
      sources.split(`export function ${name}(`).length - 1,
      1,
      name,
    );
  assert.match(
    read('components/dashboard/privacy-link.tsx'),
    /navigate\(PRIVACY_TARGET\)/,
  );
});

test('Stay in touch is gone: no box, no About entry, no call to /api/contact', () => {
  for (const gone of [
    'components/dashboard/contact-opt-in.tsx',
    'lib/user-contact.ts',
  ])
    assert.equal(fs.existsSync(new URL(gone, root)), false, gone);
  for (const dir of ['components/dashboard/', 'lib/'])
    for (const file of fs.readdirSync(new URL(dir, root)))
      // What's changed tells people it's gone, in those words.
      if (/\.(tsx?|css)$/.test(file) && file !== 'whats-changed.ts') {
        const text = words(dir + file);
        assert.doesNotMatch(
          text,
          /\/api\/contact|ContactOptIn|contact-opt-in|Stay in touch/,
          dir + file,
        );
      }
  assert.doesNotMatch(read('app/page.tsx'), /ContactOptIn|\/api\/contact/);
  assert.doesNotMatch(read('app/globals.css'), /contact-opt-in/);
  // What's changed says where the switches went and how to reach us (Andrew's words).
  assert.match(
    read('lib/whats-changed.ts'),
    /'Privacy switches are now in one place: More → Settings → Privacy\. The Stay in touch box is gone; to reach us, ask in Slack\.'/,
  );
});
