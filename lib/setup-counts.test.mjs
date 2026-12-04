import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  checkResult,
  mainButton,
  readSetupCounts,
  sendSetupCounts,
  setupCountsCopy,
} from './setup-counts.ts';

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const firstLaunch = () => source('../components/dashboard/first-launch.tsx');
const row = (id, status) => ({ id, status });
const good = [row('chip', 'good'), row('memory', 'good'), row('macos', 'good')];

test('the line and its “What’s sent” words, as given (SEO session, through BK Main)', () => {
  assert.equal(setupCountsCopy.title, 'Send anonymous setup counts');
  assert.equal(
    setupCountsCopy.detail,
    'A few one-time counts that show where setup gets stuck. No IDs, no Mac details. Off any time in More → Settings → Privacy.',
  );
  for (const words of Object.values(setupCountsCopy))
    assert.doesNotMatch(words, /alarm/i);
});

test('the line is the last line of “Keep this Mac earning”, pre-ticked, on a new install only', () => {
  const tsx = firstLaunch();
  const group = tsx.slice(
    tsx.indexOf('<fieldset className="setup-keep">'),
    tsx.indexOf('</fieldset>'),
  );
  const line = group.indexOf('{setupCountsCopy.title}');
  assert.ok(line > 0, 'inside the group');
  // After every keep-earning line and their notifications note; only the separate
  // "Stay up to date" block follows. Not next to the consent line and button.
  for (const before of [
    'keepEarningCopy.openAtLogin.title',
    'keepEarningCopy.manager.title',
    'keepEarningCopy.keepLoaded.title',
    'keepEarningCopy.notifications',
  ])
    assert.ok(group.indexOf(before) < line, before);
  assert.ok(group.indexOf('<UpdateSettings onboarding />') > line);
  assert.match(
    group,
    /\{counts\?\.available && \(\s*<label className="setup-option">/,
  );
  assert.match(tsx, /\[countsTicked, setCountsTicked\] = useState\(true\)/);
  // No box of its own and nothing near the agreement.
  assert.equal((tsx.match(/<fieldset/g) ?? []).length, 1);
  const consent = tsx.slice(tsx.indexOf('<p className="setup-consent-line">'));
  assert.ok(!consent.includes('setupCountsCopy'));
});

test('every press on the setup screen says which button it was and how the box was', () => {
  const tsx = firstLaunch();
  const finish = tsx.slice(tsx.indexOf('async function finish()'));
  // The main button reports itself first; nothing in setup waits for it.
  assert.match(
    finish,
    /^async function finish\(\) \{\s*countPress\(\s*mainButton\(\s*flowCountInputs\(flow \?\? 'new', \{ inApp, canEarn, primaryUpdate \}\),\s*\),\s*\);/,
  );
  assert.match(tsx, /onPress=\{\(\) => countPress\('update'\)\}/);
  assert.match(
    tsx,
    /sendCounts\(\{ action: 'press', button, on: countsTicked \}\)/,
  );
  assert.match(tsx, /sendCounts\(\{ action: 'set', on \}\)/);
  // One at a time, in order.
  assert.match(
    tsx,
    /countsChain\.current = countsChain\.current\.then\(\(\) => sendSetupCounts\(body\)\)/,
  );
  // The endpoint is the collector's own; the website's address is not in the page.
  assert.ok(!tsx.includes('bloomformac.com'));
  assert.ok(!source('./setup-counts.ts').includes('bloomformac.com'));
});

test('which button: Agree and set up, Agree and open dashboard, or Continue', () => {
  const at = (inApp, canEarn, primaryUpdate) =>
    mainButton({ inApp, canEarn, primaryUpdate });
  assert.equal(at(true, true, false), 'agree-setup'); // BloomGauge sets Darkbloom up
  assert.equal(at(false, true, false), 'agree'); // Darkbloom already runs
  assert.equal(at(false, true, true), 'continue'); // Continue without updating (macOS 26)
  assert.equal(at(false, false, false), 'continue'); // the viewer path (under 48 GB)
  assert.equal(at(false, false, true), 'continue'); // viewer, below macOS 26
});

test('the requirement checks as counts', () => {
  assert.deepEqual(checkResult(good, false), { passed: true });
  // Nothing while a row is still being read, or the disk check isn't known yet.
  assert.equal(
    checkResult([...good.slice(0, 2), row('macos', 'unknown')], false),
    null,
  );
  assert.equal(checkResult(good, null), null);
  assert.equal(checkResult([], false), null);
  // macOS 26 is a warning on screen, and counts as macos: passing needs 27 or later.
  assert.deepEqual(
    checkResult(
      [row('chip', 'good'), row('memory', 'bad'), row('macos', 'warn')],
      false,
    ),
    { failed: ['memory', 'macos'] },
  );
  assert.deepEqual(
    checkResult(
      [row('chip', 'bad'), row('memory', 'good'), row('macos', 'bad')],
      true,
    ),
    { failed: ['chip', 'macos', 'disk'] },
  );
  assert.deepEqual(checkResult(good, true), { failed: ['disk'] });
});

test('the collector’s view is read strictly; unavailable is never on', () => {
  assert.deepEqual(readSetupCounts({ available: true, on: true }), {
    available: true,
    on: true,
  });
  assert.deepEqual(readSetupCounts({ available: false, on: true }), {
    available: false,
    on: false,
  });
  for (const bad of [
    null,
    [],
    {},
    { available: 'yes', on: true },
    { available: true },
  ])
    assert.equal(readSetupCounts(bad), null);
});

test('one change is a small JSON POST with its own action header; failures send nothing', async () => {
  const calls = [];
  const realFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (url, init) => {
      calls.push({ url, init });
      return new Response(JSON.stringify({ available: true, on: false }), {
        status: 200,
      });
    };
    const reply = await sendSetupCounts({ action: 'set', on: false });
    assert.deepEqual(reply, {
      view: { available: true, on: false },
      macOnly: false,
    });
    assert.equal(calls[0].url, '/api/setup-counts');
    assert.equal(calls[0].init.method, 'POST');
    assert.deepEqual(calls[0].init.headers, {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'setup-counts',
    });
    assert.deepEqual(JSON.parse(calls[0].init.body), {
      action: 'set',
      on: false,
    });
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ status: 'mac_only' }), { status: 403 });
    assert.deepEqual(await sendSetupCounts({ action: 'set', on: true }), {
      view: null,
      macOnly: true,
    });
    globalThis.fetch = async () => {
      throw new TypeError('offline');
    };
    assert.deepEqual(await sendSetupCounts({ action: 'set', on: true }), {
      view: null,
      macOnly: false,
    });
  } finally {
    globalThis.fetch = realFetch;
  }
});

test('More → Settings → Privacy has the same switch; only a new install can turn it on', async () => {
  const tsx = source('../components/dashboard/privacy-settings.tsx');
  const row = tsx.slice(
    tsx.indexOf('export function SetupCountsSetting'),
    tsx.indexOf('export function AutoSendSetting'),
  );
  // Beta 56: the row always shows (Privacy lists every switch); a Mac set up on an earlier
  // build reads available: false, so it shows off and can't be turned on.
  assert.doesNotMatch(row, /return null;/);
  assert.match(row, /checked=\{!!value\?\.on\}/);
  assert.match(row, /disabled=\{busy \|\| !value\?\.available\}/);
  assert.match(row, /<strong>\{setupCountsCopy\.title\}<\/strong>/);
  assert.match(row, /sendSetupCounts\(\{ action: 'set', on \}\)/);
  assert.match(tsx, /Turn this on in BloomGauge on your Mac\./);
  const { privacyRow } = await import('./privacy.ts');
  assert.equal(privacyRow('setup-counts').title, setupCountsCopy.title);
  assert.match(privacyRow('setup-counts').line, /New installs only\.$/);
  assert.equal(setupCountsCopy.setting, undefined);
});
