// Pay summaries, the page's side (lib/pay-sharing.ts, components/dashboard/pay-sharing.tsx):
// part of "anonymous usage data" since beta 52 (Andrew, Oct 3 11:48). The switch in More →
// Help & feedback, the Models screen's line, the requests, and the words: no card, no list of
// what is shared, no "pay summaries" in the app. No network: every request goes to a stub.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

import {
  PAY_SHARING_ACTION,
  PAY_SHARING_PATH,
  estimatesLine,
  readPaySharing,
  requestPaySharing,
} from './pay-sharing.ts';

const root = new URL('../', import.meta.url);
const read = (path) => fs.readFileSync(new URL(path, root), 'utf8');
// The code without its comments: what a person can see.
const words = (path) =>
  read(path)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/\s\/\/ .*$/gm, '');
const status = (extra = {}) => ({
  schema: 2,
  available: true,
  on: true,
  macsLikeThis: 3,
  ...extra,
});

test('the Mac’s reply, read strictly', () => {
  assert.deepEqual(readPaySharing(status()), status());
  assert.deepEqual(
    readPaySharing(status({ on: false })),
    status({ on: false }),
  );
  // No switch where it isn't available (the setup preview, a test build): never on.
  assert.deepEqual(
    readPaySharing(status({ available: false })),
    status({ available: false, on: false }),
  );
  for (const bad of [
    null,
    [],
    {},
    status({ schema: 1 }),
    status({ on: 'yes' }),
    status({ available: 1 }),
    status({ macsLikeThis: -1 }),
    status({ macsLikeThis: 1.5 }),
    status({ macsLikeThis: '3' }),
  ])
    assert.equal(readPaySharing(bad), null, JSON.stringify(bad));
});

test('requests go to the Mac’s own API with their action header, never to the website', async () => {
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(status()), { status: 200 });
  };
  assert.deepEqual(await requestPaySharing(undefined, fetcher), {
    status: status(),
    error: '',
  });
  assert.equal(calls[0].url, PAY_SHARING_PATH);
  assert.equal(calls[0].url, '/api/pay-sharing');
  assert.equal(calls[0].init.method, 'GET');
  assert.equal(calls[0].init.body, undefined);
  await requestPaySharing(false, fetcher);
  assert.equal(calls[1].init.method, 'POST');
  assert.deepEqual(calls[1].init.headers, {
    'Content-Type': 'application/json',
    'X-Bloom-Action': PAY_SHARING_ACTION,
  });
  assert.equal(PAY_SHARING_ACTION, 'pay-sharing');
  assert.equal(calls[1].init.body, '{"enabled":false}');
  // The Mac's own words when it didn't change: the phone turning it on, an unconfirmed delete.
  const refused = async () =>
    new Response(
      JSON.stringify({ error: 'Turn this on in BloomGauge on your Mac.' }),
      { status: 403 },
    );
  assert.deepEqual(await requestPaySharing(true, refused), {
    status: null,
    error: 'Turn this on in BloomGauge on your Mac.',
  });
  const offline = async () => {
    throw new TypeError('offline');
  };
  assert.deepEqual(await requestPaySharing(true, offline), {
    status: null,
    error: '',
  });
  for (const file of [
    'lib/pay-sharing.ts',
    'components/dashboard/pay-sharing.tsx',
  ])
    assert.ok(!read(file).includes('bloomformac.com'), file);
});

test('the Models screen’s line states only the recorded count', () => {
  assert.equal(
    estimatesLine(4),
    'Estimates for Macs like yours: built from about 4 Macs at a time.',
  );
  assert.equal(
    estimatesLine(1),
    'Estimates for Macs like yours: built from about 1 Mac at a time.',
  );
  assert.equal(
    estimatesLine(14, 3),
    'Estimates for Macs like yours: built from about 14 Macs at a time over 3 days.',
  );
  assert.equal(
    estimatesLine(2, 1),
    'Estimates for Macs like yours: built from about 2 Macs at a time over 1 day.',
  );
  for (const none of [0, -1, 1.5, Number.NaN])
    assert.equal(
      estimatesLine(none),
      'Estimates for Macs like yours: built from this Mac’s own history.',
    );
  // It only reads: no "Share yours" nudge from the Models screen any more.
  const panel = read('components/dashboard/pay-sharing.tsx');
  const line = panel.slice(panel.indexOf('export function StartingEstimates'));
  assert.doesNotMatch(line, /requestPaySharing\(\s*[^)\s]/);
  assert.doesNotMatch(panel, /Share yours|navigate\(/);
});

test('one switch: pay summaries have no switch of their own (lib/usage-data.ts)', () => {
  // Beta 56: More › Settings › Privacy, one row for both parts.
  const privacy = read('components/dashboard/privacy-settings.tsx');
  assert.match(privacy, /<FeatureCountsSetting \/>\s*<ActivitySharingSetting \/>\s*<SetupCountsSetting \/>/);
  for (const file of [
    'components/dashboard/privacy-settings.tsx',
    'components/dashboard/support-diagnostics.tsx',
    'components/dashboard/help-screen.tsx',
  ])
    assert.doesNotMatch(read(file), /PaySharingSetting/, file);
  const panel = read('components/dashboard/pay-sharing.tsx');
  assert.doesNotMatch(
    panel,
    /PaySharingSetting|checkbox|requestPaySharing\(on\)/,
  );
  assert.match(read('lib/usage-data.ts'), /requestPaySharing\(on, fetcher\)/);
});

test('no card and no About panel: the old opt-in is gone everywhere', () => {
  for (const gone of [
    'components/dashboard/pay-invitation.tsx',
    'lib/pay-invitation.ts',
    'native/pay_invitation.py',
  ])
    assert.equal(fs.existsSync(new URL(gone, root)), false, gone);
  const page = read('app/page.tsx');
  assert.doesNotMatch(page, /PayInvitation|pay-invitation/);
  const about = read('components/dashboard/about-bloom.tsx');
  assert.doesNotMatch(about, /PaySharing|pay-sharing/);
  for (const file of fs.readdirSync(new URL('components/dashboard/', root)))
    if (file.endsWith('.tsx'))
      assert.doesNotMatch(
        read('components/dashboard/' + file),
        /pay-invitation|Improve starting estimates|Share pay summaries/,
        file,
      );
  assert.doesNotMatch(read('app/globals.css'), /pay-invitation/);
  assert.doesNotMatch(
    read('native/collector.py'),
    /pay_invitation|\/api\/pay-invitation/,
  );
});

test('the words: just “anonymous usage data”, no pay details, no tracking', async () => {
  const { usageDataLine } = await import('./setup-defaults.ts');
  const app = [
    usageDataLine,
    words('components/dashboard/pay-sharing.tsx'),
    words('lib/pay-sharing.ts'),
  ].join('\n');
  for (const banned of [
    /pay summar/i,
    /\bcurves?\b/i,
    /chip family|memory (range|band)/i,
    /\btrack(ing|ed|s)?\b/i,
    /to make (it|BloomGauge) simpler/i,
    /on by default/i,
    /open[- ]source|Terminal|\bdarkbloom [a-z]/,
  ])
    assert.doesNotMatch(app, banned);
  assert.match(usageDataLine, /anonymous usage data/);
});
