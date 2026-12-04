import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  CONFIRM_LABELS,
  DARKBLOOM_API_CONSOLE,
  KEY_SHAPE_HINT,
  NUDGE_HOW,
  NUDGE_KEY_ACTION,
  NUDGE_KEY_PATH,
  NUDGE_WHY,
  QUESTIONS,
  changeRequest,
  looksLikeKey,
  readNudgeKey,
  NUDGE_KEY_SECTION,
  SET_UP_TEST_MY_MAC,
  TEST_MY_MAC,
  testButtonLabel,
  testLine,
  testWait,
} from './nudge-key.ts';

const read = (relative) =>
  readFileSync(new URL(relative, import.meta.url), 'utf8');
const KEY = 'sk-db-' + '0123456789abcdef'.repeat(4);
const view = (over = {}) => ({
  available: true,
  saved: true,
  test: null,
  nextTestAt: null,
  at: 1_790_000_000,
  ...over,
});
const clock = (at) => `@${at}`;

test('the view is read strictly; anything else hides the section', () => {
  assert.deepEqual(readNudgeKey(view()), view());
  assert.deepEqual(
    readNudgeKey(view({ saved: null, available: false })),
    view({ saved: null, available: false }),
  );
  const sending = { state: 'sending', at: 1, model: 'gemma' };
  const done = {
    state: 'done',
    at: 2,
    model: 'gemma',
    result: 'busy',
    label: 'Darkbloom said busy',
    text: 'Darkbloom said this Mac is busy. Try again in a few minutes.',
  };
  assert.ok(readNudgeKey(view({ test: sending })));
  assert.ok(readNudgeKey(view({ test: done, nextTestAt: 3 })));
  for (const bad of [
    null,
    [],
    'x',
    view({ available: 'yes' }),
    view({ saved: 'true' }),
    view({ test: { ...done, result: 'maybe' } }),
    view({ test: { ...done, text: 'x'.repeat(401) } }),
    view({ test: { state: 'sending', at: 'now', model: 'gemma' } }),
    view({ nextTestAt: 'soon' }),
    view({ at: Infinity }),
  ])
    assert.equal(readNudgeKey(bad), null);
});

test('a pasted key is checked loosely, like the Mac does', () => {
  assert.equal(looksLikeKey(KEY), true);
  assert.equal(looksLikeKey(`  ${KEY}\n`), true);
  assert.equal(looksLikeKey('eigeninference-' + 'a1b2'.repeat(10)), true);
  for (const bad of [
    '',
    'sk-db-short',
    `${KEY.slice(0, 20)} ${KEY.slice(20)}`,
    `${KEY}"`,
    `-w${KEY}`,
    'x'.repeat(300),
    // This Mac's Darkbloom login, not an API key.
    'eigeninference-pt-' + 'a'.repeat(40),
  ])
    assert.equal(looksLikeKey(bad), false, bad);
  assert.match(KEY_SHAPE_HINT, /starts with sk-db-/);
});

test('every change is explicit and confirmed; only Save carries the key', () => {
  const id = '6f1c1a0e-0000-4000-8000-000000000001';
  assert.deepEqual(changeRequest('save', `  ${KEY} `, id), {
    action: 'save',
    key: KEY,
    confirmed: true,
  });
  assert.deepEqual(changeRequest('remove', KEY, id), {
    action: 'remove',
    confirmed: true,
  });
  assert.deepEqual(changeRequest('test', KEY, id), {
    action: 'test',
    requestId: id,
    confirmed: true,
  });
  assert.deepEqual(Object.keys(QUESTIONS), ['save', 'remove', 'test']);
  assert.deepEqual(Object.keys(CONFIRM_LABELS), ['save', 'remove', 'test']);
  assert.equal(NUDGE_KEY_PATH, '/api/nudge-key');
  assert.equal(NUDGE_KEY_ACTION, 'nudge-key');
});

test('the result line and the wait are plain', () => {
  assert.equal(testLine(view(), clock), null);
  assert.equal(
    testLine(
      view({ test: { state: 'sending', at: 1, model: 'gemma' } }),
      clock,
    ),
    'Sending a test request… Darkbloom can take up to 90 seconds.',
  );
  assert.equal(
    testLine(
      view({
        test: {
          state: 'done',
          at: 5,
          model: 'gemma',
          result: 'worked',
          label: 'Worked',
          text: 'Darkbloom sent the test request to this Mac, and it answered.',
        },
      }),
      clock,
    ),
    'Worked · @5 · Darkbloom sent the test request to this Mac, and it answered.',
  );
  assert.equal(
    testWait(view({ nextTestAt: 200 }), 100, clock),
    'Test again at @200.',
  );
  assert.equal(testWait(view({ nextTestAt: 200 }), 200, clock), null);
  assert.equal(
    testWait(
      view({ nextTestAt: 200, test: { state: 'sending', at: 1, model: 'm' } }),
      100,
      clock,
    ),
    null,
  );
});

test('plain words, no Terminal, and the link goes to Darkbloom’s API console', () => {
  const words = [
    NUDGE_WHY,
    NUDGE_HOW,
    KEY_SHAPE_HINT,
    ...Object.values(QUESTIONS),
  ];
  for (const line of words)
    assert.doesNotMatch(line, /Terminal|security add|\bdarkbloom [a-z]/, line);
  assert.equal(
    NUDGE_WHY,
    'Lets BloomGauge send a test request through Darkbloom to wake routing when your Mac stops getting work.',
  );
  assert.match(NUDGE_HOW, /“My machine only”/);
  // Darkbloom's console-ui names this page "API console" (navigation items.ts).
  assert.equal(
    DARKBLOOM_API_CONSOLE,
    'https://console.darkbloom.dev/api-console',
  );
  assert.match(NUDGE_HOW, /Darkbloom’s API console/);
  assert.match(
    read('../components/dashboard/nudge-key.tsx'),
    /href=\{DARKBLOOM_API_CONSOLE\}/,
  );
});

test('the section: a password field, every change confirmed, Mac only', () => {
  const component = read('../components/dashboard/nudge-key.tsx');
  assert.match(component, /type="password"/);
  assert.match(component, /autoComplete="off"/);
  // The key is never shown again: the saved state has no field and no value.
  assert.doesNotMatch(component, /\{key\}<|value=\{view/);
  // Every change goes through the confirmation (ask → confirming → confirm).
  assert.doesNotMatch(
    component,
    /onClick=\{\(\) => void confirm\(\)\}[\s\S]*onClick=\{\(\) => void confirm\(\)\}/,
  );
  assert.match(component, /ask\('save'\)/);
  assert.match(component, /ask\('remove'\)/);
  assert.match(component, /ask\('test'\)/);
  assert.match(component, /QUESTIONS\[confirming\]/);
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  // 1.62 polish: Test my Mac is a row of the This Mac card on Control → Now (the Mac and the
  // phone), with the key's setup folded under it on the Mac; no More section.
  assert.match(tab, /\{data && <ThisMacActions serving=\{serving\} \/>\}/);
  assert.doesNotMatch(tab, /<NudgeKey|<MoreSection/);
  const card = read('../components/dashboard/this-mac-actions.tsx');
  assert.match(
    card,
    /<StdCard title="This Mac"[\s\S]*<TestMyMacRow \/>\s*<\/StdRows>/,
  );
  assert.match(component, /<ActionRow\s+label=\{TEST_MY_MAC\}/);
  assert.match(component, /<FoldRow\s+id=\{NUDGE_KEY_SECTION\}/);
  assert.match(component, /!view\.remote && \(/);
  assert.match(component, /view\.saved === false && view\.remote/);
});

// ---- Test my Mac away from the section (beta 55) ------------------------------------------

test('the button elsewhere: the test with a key, the way to the section without, nothing on the phone', () => {
  assert.equal(testButtonLabel(view()), TEST_MY_MAC);
  assert.equal(testButtonLabel(view({ saved: false })), SET_UP_TEST_MY_MAC);
  assert.equal(testButtonLabel(view({ saved: null })), SET_UP_TEST_MY_MAC);
  // No view (refused or unreachable) → nothing; the setup preview says unavailable. The phone
  // gets a view since 1.60 (remote: true) and the same button.
  assert.equal(testButtonLabel(null), null);
  assert.equal(testButtonLabel(view({ available: false, saved: null })), null);
  assert.equal(TEST_MY_MAC, 'Test my Mac');
  assert.equal(SET_UP_TEST_MY_MAC, 'Set up Test my Mac…');
  assert.equal(NUDGE_KEY_SECTION, 'nudge-key');
});

test('Why not earning? and the Overview ⋯ menu show the same button, with the same handler', () => {
  const component = read('../components/dashboard/nudge-key.tsx');
  // One hook holds the handler; the section and the buttons elsewhere both use it.
  assert.match(component, /function useNudgeKey\(\)/);
  assert.match(component, /export function TestMyMac\(/);
  const testMyMac = component
    .split('export function TestMyMac(')[1]
    .split('export function TestMyMacRow(')[0];
  assert.match(testMyMac, /const n = useNudgeKey\(\)/);
  assert.match(testMyMac, /if \(!label \|\| !n\.view\) return null/);
  // The test still asks first (QUESTIONS.test → Send test), as the section's button does.
  assert.match(testMyMac, /n\.ask\('test'\)/);
  assert.match(testMyMac, /QUESTIONS\.test/);
  assert.match(testMyMac, /CONFIRM_LABELS\.test/);
  // No key: the button leads to Control → Now and reveals the section.
  assert.match(testMyMac, /revealNudgeKey\(\);\s*navigate\('now'\)/);
  // The section answers a reveal (the flag, or "#nudge-key" from the menu bar's App.swift).
  assert.match(
    component,
    /window\.location\.hash === `#\$\{NUDGE_KEY_SECTION\}`/,
  );
  assert.match(component, /id=\{NUDGE_KEY_SECTION\}/);
  // Why not earning?: at the top, under the Restart Darkbloom / action offer, before the chain.
  const why = read('../components/dashboard/guardian-why.tsx');
  assert.match(why, /import \{ TestMyMac \} from '.\/nudge-key'/);
  // Pass 3: in a quiet spell with no fix it sits under the "Your move" line; not before setup.
  assert.match(
    why,
    /<ActionBox[\s\S]*?\/>[\s)]*\}\s*\{\/\* Test my Mac[\s\S]*?\*\/\}\s*\{move \? \(\s*<div className="guardian-move">[\s\S]*?<TestMyMac \/>\s*<\/div>\s*\) : \(\s*!settingUp && <TestMyMac \/>\s*\)\}\s*<ol className="guardian-chain">/,
  );
  // The hero's ⋯ menu (Page options): a menu item with its note line.
  const layout = read('../components/dashboard/earnings-layout.tsx');
  assert.match(layout, /import \{ TestMyMac \} from '.\/nudge-key'/);
  assert.match(
    layout,
    /aria-label="Page options"[\s\S]*?<div className="layout-menu-items" role="menu">[\s\S]*?<TestMyMac menu \/>[\s\S]*?<\/div>\s*<\/details>/,
  );
  assert.match(testMyMac, /const role = menu \? 'menuitem' : undefined/);
  assert.match(testMyMac, /menu \? 'layout-menu-note' : 'small muted'/);
  // Phone: unchanged. The buttons render nothing (no view), and no new copy says otherwise.
  assert.doesNotMatch(why, /Test my Mac from BloomGauge on the Mac/);
});

test('the native app shares the route: the menu bar item and its token', () => {
  const app = read('../native/App.swift');
  const relay = read('../native/NotificationRelay.swift');
  assert.match(relay, /let bloomTestMyMacTitle="Test my Mac"/);
  assert.match(relay, /let bloomTestMyMacSetupTitle="Set up Test my Mac…"/);
  assert.match(relay, /let bloomTestMyMacTestingTitle="Testing…"/);
  // The same words as testLine: "<label> · <time> · <text>", and the same sending line.
  assert.match(
    relay,
    /return "\\\(done\.label\) · \\\(clock\(at\)\) · \\\(done\.text\)"/,
  );
  assert.equal(
    testLine(view({ test: { state: 'sending', at: 1, model: 'm' } }), clock),
    'Sending a test request… Darkbloom can take up to 90 seconds.',
  );
  assert.match(
    relay,
    /let bloomNudgeSendingLine="Sending a test request… Darkbloom can take up to 90 seconds\."/,
  );
  // The same request as the page's: POST /api/nudge-key, action test, confirmed, a request id.
  assert.match(
    app,
    /nativeRequest\("\/api\/nudge-key",action:"nudge-key",body:\["action":"test","requestId":id,"confirmed":true\]/,
  );
  const python = read('../native/nudge_key.py');
  assert.match(python, /def native_ok\(handler\)/);
  assert.match(python, /counts\.record\(\{'action\.test_my_mac': 1\}\)/);
});
