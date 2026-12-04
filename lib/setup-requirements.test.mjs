import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  macOSMajor,
  macRequirements,
  smallMemoryNote,
  SOFTWARE_UPDATE_URL,
} from './setup-requirements.ts';
import {
  loginItemNote,
  readSetupReply,
  sendSetup,
  setupBridge,
  SETUP_RESULT_EVENT,
} from './setup-bridge.ts';

const good = {
  architecture: 'arm64',
  chip: 'Apple M4 Max',
  macOS: '27.0',
  memoryGB: 64,
};
const status = (checks) =>
  Object.fromEntries(checks.rows.map((row) => [row.id, row.status]));

test('macOS versions are read strictly', () => {
  assert.equal(macOSMajor('27.0'), 27);
  assert.equal(macOSMajor('26.6.1'), 26);
  assert.equal(macOSMajor('15'), 15);
  for (const bad of ['', null, undefined, 'macOS 27', '27.0 beta', '27..0'])
    assert.equal(macOSMajor(bad), null, String(bad));
});

test('all good: three green checks, no Software Update', () => {
  const checks = macRequirements(good);
  assert.deepEqual(status(checks), {
    chip: 'good',
    memory: 'good',
    macos: 'good',
  });
  assert.equal(checks.softwareUpdate, null);
  assert.equal(checks.canEarn, true);
  assert.equal(checks.rows[0].title, 'Apple M4 Max');
  assert.equal(checks.rows[1].title, '64 GB memory');
  assert.equal(checks.rows[2].title, 'macOS 27.0');
});

test('macOS 26 works for now, with Software Update recommended', () => {
  const checks = macRequirements({ ...good, macOS: '26.6' });
  assert.equal(status(checks).macos, 'warn');
  assert.equal(checks.softwareUpdate, 'recommended');
  assert.equal(checks.canEarn, true);
  assert.match(checks.rows[2].detail, /^Gets paid requests for now, but no base reward below macOS 27\./);
  assert.match(checks.rows[2].detail, /skips the device-management profile/);
  // With Darkbloom already set up, the reason is the profile being retired.
  const running = macRequirements({
    ...good,
    macOS: '26.6',
    darkbloomInstalled: true,
  });
  assert.match(running.rows[2].detail, /retiring/);
});

test('below macOS 26: update first; BloomGauge still works as a viewer', () => {
  const checks = macRequirements({ ...good, macOS: '15.4' });
  assert.equal(status(checks).macos, 'bad');
  assert.equal(checks.softwareUpdate, 'required');
  assert.equal(checks.canEarn, false);
  assert.match(checks.rows[2].detail, /^Update macOS first/);
  assert.match(checks.rows[2].detail, /viewer/);
});

test('under 48 GB: Darkbloom needs 48 GB+ for new Macs; viewer still works', () => {
  for (const memoryGB of [16, 24, 32, 36, 47]) {
    const checks = macRequirements({ ...good, memoryGB });
    assert.equal(status(checks).memory, 'bad', String(memoryGB));
    assert.equal(checks.canEarn, false);
    assert.match(
      checks.rows[1].detail,
      /^Darkbloom needs 48 GB or more for new Macs\. .*BloomGauge still works as a viewer\.$/,
    );
    assert.doesNotMatch(checks.rows[1].detail, /\$|cents/); // no $ figures: pay moves
  }
  assert.equal(
    status(macRequirements({ ...good, memoryGB: 48 })).memory,
    'good',
  );
});

test('small Macs: 24 GB or less vs 25–47 GB, new vs Darkbloom already installed (beta 52)', () => {
  const detail = (memoryGB, darkbloomInstalled) =>
    macRequirements({ ...good, memoryGB, darkbloomInstalled }).rows[1].detail;
  for (const gb of [8, 16, 24]) {
    assert.match(
      detail(gb, false),
      /^Darkbloom needs 48 GB or more for new Macs\. With 24 GB or less, a Mac almost never has room to load a model, so it would earn little or nothing\. BloomGauge still works as a viewer\.$/,
    );
    assert.match(
      detail(gb, true),
      /^Darkbloom accepted this Mac earlier, but with 24 GB or less it almost never has room to load a model, so expect little or no earnings\. BloomGauge shows you what it does\.$/,
    );
  }
  for (const gb of [25, 32, 36, 47]) {
    assert.match(
      detail(gb, false),
      /^Darkbloom needs 48 GB or more for new Macs\. Below that, only small models fit, and they pay very little\. BloomGauge still works as a viewer\.$/,
    );
    assert.match(
      detail(gb, true),
      /^Darkbloom accepted this Mac earlier, but with under 48 GB only small models fit, and they pay very little\. BloomGauge shows you what it does\.$/,
    );
  }
  assert.match(detail(24.4, false), /24 GB or less/); // rounds like the row title
  assert.equal(detail(48, true), 'Darkbloom needs 48 GB or more.');
});

test('small Macs are told plainly; 48 GB and up are not', () => {
  assert.match(
    smallMemoryNote(36),
    /36 GB.*48 GB or more.*very little.*viewer/,
  );
  assert.match(
    smallMemoryNote(16),
    /^This Mac has 16 GB of memory\. .*little or nothing.*viewer\.$/,
  );
  assert.match(
    smallMemoryNote(24, true),
    /^This Mac has 24 GB of memory\. Darkbloom accepted this Mac earlier.*little or no earnings\. BloomGauge shows you what it does\.$/,
  );
  assert.match(
    smallMemoryNote(36, true),
    /accepted this Mac earlier.*very little/,
  );
  assert.equal(smallMemoryNote(48), null);
  assert.equal(smallMemoryNote(47.9), null); // rounds to 48
  assert.equal(smallMemoryNote(128), null);
  assert.equal(smallMemoryNote(null), null);
  assert.equal(smallMemoryNote(Number.NaN), null);
});

test('Intel Macs are told plainly', () => {
  const checks = macRequirements({ ...good, architecture: 'x86_64', chip: '' });
  assert.equal(status(checks).chip, 'bad');
  assert.equal(checks.rows[0].title, 'Intel Mac');
  assert.equal(checks.canEarn, false);
});

test('facts not read yet are "checking", not failures', () => {
  const checks = macRequirements({});
  assert.deepEqual(status(checks), {
    chip: 'unknown',
    memory: 'unknown',
    macos: 'unknown',
  });
  assert.equal(checks.softwareUpdate, null);
  assert.equal(checks.canEarn, true);
});

test('the button opens exactly Software Update', () => {
  assert.equal(
    SOFTWARE_UPDATE_URL,
    'x-apple.systempreferences:com.apple.Software-Update-Settings.extension',
  );
  const swift = readFileSync(
    new URL('../native/App.swift', import.meta.url),
    'utf8',
  );
  assert.ok(swift.includes(`URL(string:"${SOFTWARE_UPDATE_URL}")`));
});

test('the app’s answers are checked before they are shown', () => {
  const id = '3f2504e0-4f89-41d3-9a0c-0305e82c3301';
  assert.deepEqual(readSetupReply({ requestId: id, openAtLogin: 'on' }), {
    requestId: id,
    openAtLogin: 'on',
    opened: false,
    moved: false,
    watching: false,
  });
  assert.equal(
    readSetupReply({ requestId: id, openAtLogin: 'approval', opened: true })
      ?.opened,
    true,
  );
  for (const bad of [
    null,
    { requestId: 'x', openAtLogin: 'on' },
    { requestId: id, openAtLogin: 'maybe' },
    { requestId: id, openAtLogin: 'on', opened: 'yes' },
  ])
    assert.equal(readSetupReply(bad), null);
  for (const state of ['on', 'off', 'approval', 'preview'])
    assert.ok(loginItemNote(state).length > 0);
  assert.match(loginItemNote('approval'), /Login Items/);
});

test('no app bridge: nothing is sent and nothing waits', async () => {
  assert.equal(setupBridge({}), null);
  assert.equal(await sendSetup('status', {}, 50, fakeWindow(null).scope), null);
});

test('the bridge answers the matching request only', async () => {
  const w = fakeWindow((message, scope) => {
    // Someone else's answer first, then ours.
    scope.dispatch({
      requestId: '00000000-0000-4000-8000-000000000000',
      openAtLogin: 'off',
    });
    scope.dispatch({
      requestId: message.requestId,
      openAtLogin: 'on',
      opened: true,
    });
  });
  const reply = await sendSetup('software-update', {}, 1000, w.scope);
  assert.equal(reply.openAtLogin, 'on');
  assert.equal(reply.opened, true);
  assert.deepEqual(Object.keys(w.sent[0]).sort(), ['action', 'requestId']);
  assert.equal(w.sent[0].action, 'software-update');
  assert.equal(w.listeners.size, 0); // cleaned up
});

test('a silent app times out to null', async () => {
  const w = fakeWindow(() => {});
  assert.equal(await sendSetup('status', {}, 20, w.scope), null);
  assert.equal(w.listeners.size, 0);
});

function fakeWindow(onMessage) {
  const listeners = new Set();
  const sent = [];
  const scope = {
    crypto: { randomUUID: () => '3f2504e0-4f89-41d3-9a0c-0305e82c3301' },
    addEventListener: (name, fn) => {
      assert.equal(name, SETUP_RESULT_EVENT);
      listeners.add(fn);
    },
    removeEventListener: (_name, fn) => listeners.delete(fn),
    dispatch: (detail) => [...listeners].forEach((fn) => fn({ detail })),
    webkit: onMessage
      ? {
          messageHandlers: {
            bloomSetup: {
              postMessage: (message) => {
                sent.push(message);
                onMessage(message, scope);
              },
            },
          },
        }
      : undefined,
  };
  return { scope, sent, listeners };
}

test('under 48 GB, the memory row links Darkbloom’s earnings calculator', () => {
  const small = macRequirements({ ...good, memoryGB: 32 }).rows[1];
  assert.deepEqual(small.link, {
    href: 'https://console.darkbloom.dev/earn',
    label: 'Open the earnings calculator',
  });
  assert.equal(
    macRequirements({ ...good, memoryGB: 64 }).rows[1].link,
    undefined,
  );
  assert.equal(
    macRequirements({ ...good, memoryGB: null }).rows[1].link,
    undefined,
  );
  const tsx = readFileSync(
    new URL('../components/dashboard/first-launch.tsx', import.meta.url),
    'utf8',
  );
  assert.match(tsx, /link=\{row\.link\}/);
});
