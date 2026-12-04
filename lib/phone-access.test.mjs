import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  allowedPhonePort,
  customPort,
  isPeerOrigin,
  normalizeOrigin,
  PHONE_PORTS,
  plainLogin,
  PORT_WHY,
  refusedLine,
  startingPort,
  TAGGED_LOGIN_WHY,
} from './phone-access.ts';

const source = (name) =>
  readFileSync(
    new URL(`../components/dashboard/${name}`, import.meta.url),
    'utf8',
  );
const screen = () => source('phone-access.tsx');

test('a tagged Mac asks for a login that looks like a Tailscale login', () => {
  for (const login of [
    'owner@example.com',
    '  owner@example.com ',
    'name@github',
    'name@passkey',
  ])
    assert.equal(plainLogin(login), true, login);
  for (const login of [
    '',
    '   ',
    'tagged-devices',
    'bloom.example.ts.net',
    'two words@example.com',
    'a@b@c',
    '@example.com',
    'owner@',
    'x'.repeat(250) + '@example.com',
  ])
    assert.equal(plainLogin(login), false, login);
});

test('the tagged setup says why in one sentence, without Terminal commands', () => {
  assert.equal(
    TAGGED_LOGIN_WHY,
    'This Mac is tagged in Tailscale, so it has no owner account. Enter the Tailscale login your phone uses; only that login can open this dashboard.',
  );
  const source = screen();
  assert.match(
    source,
    /<label htmlFor="phone-login">Your Tailscale login<\/label>/,
  );
  assert.match(source, /<p>\{TAGGED_LOGIN_WHY\}<\/p>/);
  // The login goes with Enable only on a tagged Mac, and Enable waits for one.
  assert.match(
    source,
    /action !== 'enable'\s*\? \{ action \}\s*: data\.tagged\s*\? \{ action, port, login: login\.trim\(\) \}\s*: \{ action, port \}/,
  );
  assert.match(source, /\(data\.tagged && !plainLogin\(login\)\)/);
  assert.doesNotMatch(
    source,
    /tailscale (serve|up|set|status)|sudo |Terminal/i,
  );
});

test('a refused device is named by its login domain only, with what to do', () => {
  assert.equal(
    refusedLine('example.com', false, 'owner@example.org'),
    'A device signed in to Tailscale with an account ending in @example.com was refused: only owner@example.org can open this dashboard. On that device, sign in to Tailscale as owner@example.org, then reload the page.',
  );
  assert.equal(
    refusedLine('github', true, 'owner@example.org'),
    'A device signed in to Tailscale with an account ending in @github was refused: only owner@example.org can open this dashboard. Sign in on that device with owner@example.org, or turn off phone access and enable it again with the right login.',
  );
  assert.match(
    refusedLine(null, true, undefined),
    /with another account was refused: only the login you allowed can open/,
  );
  assert.match(
    refusedLine(null, false, undefined),
    /only this Mac’s Tailscale account can open/,
  );
  for (const line of [
    refusedLine('example.com', false, 'o@x.org'),
    refusedLine('example.com', true, 'o@x.org'),
  ]) {
    assert.doesNotMatch(line, /tailscale (serve|up|set)|Terminal|Optimizer/i);
  }
  const source = screen();
  // Shown while refusals happen (beta 56: the section is always open, no header chip).
  assert.match(
    source,
    /\{data\?\.refused && \(\s*<p className="notice" role="alert">\s*\{refusedLine\(/,
  );
});

test('phone access offers 8443, 443 and 10000, or a custom 1024–65535 port, never any port', () => {
  assert.deepEqual([...PHONE_PORTS], [8443, 443, 10000]);
  for (const port of [8443, 443, 10000, 1024, 5251, 5253, 12345, 65535])
    assert.equal(allowedPhonePort(port), true, String(port));
  for (const port of [
    0,
    -1,
    22,
    80,
    444,
    1023,
    5252,
    65536,
    8443.5,
    NaN,
    '8443',
    null,
  ])
    assert.equal(allowedPhonePort(port), false, String(port));
  assert.equal(customPort(' 12345 '), 12345);
  assert.equal(customPort('443'), 443);
  for (const text of [
    '',
    '80',
    '1023',
    '5252',
    '65536',
    '08443',
    '84 43',
    '8443.0',
    '-8443',
    'abc',
    '1e4',
  ])
    assert.equal(customPort(text), null, text);
  // Setup starts on 8443 unless another service already uses it there.
  assert.equal(startingPort(), 8443);
  assert.equal(startingPort([8443]), 443);
  assert.equal(startingPort([8443, 443]), 10000);
  assert.equal(
    PORT_WHY,
    'Use another port if something else on this Mac already uses 8443 in Tailscale.',
  );
});

test('another Mac’s address keeps its port: pasted and as My Macs lists it', () => {
  for (const [pasted, origin] of [
    [
      'https://studio.tail.ts.net:8443/?screen=overview',
      'https://studio.tail.ts.net:8443',
    ],
    [' https://Studio.Tail.ts.net:10000/ ', 'https://studio.tail.ts.net:10000'],
    ['https://studio.tail.ts.net', 'https://studio.tail.ts.net:443'],
    ['https://studio.tail.ts.net:443/x', 'https://studio.tail.ts.net:443'],
    ['https://studio.tail.ts.net:12345', 'https://studio.tail.ts.net:12345'],
  ]) {
    assert.equal(normalizeOrigin(pasted), origin, pasted);
    assert.equal(isPeerOrigin(origin), true, origin);
  }
  // Not https, or not a URL: passed on for machines.py to refuse in words.
  assert.equal(
    normalizeOrigin('http://studio.tail.ts.net:8443/x'),
    'http://studio.tail.ts.net:8443',
  );
  assert.equal(normalizeOrigin(' studio '), 'studio');
  for (const value of [
    'https://studio.tail.ts.net',
    'https://studio.tail.ts.net:80',
    'https://studio.tail.ts.net:5252',
    'https://studio.tail.ts.net:08443',
    'https://studio.tail.ts.net:8443/',
    'http://studio.tail.ts.net:8443',
    'https://studio.tail.ts.net.evil.com:8443',
    'https://127.0.0.1:8443',
    null,
  ])
    assert.equal(isPeerOrigin(value), false, String(value));
});

test('setup picks the port and sends it; My Macs and flow C use the shared address rules', () => {
  const phone = screen();
  assert.match(
    phone,
    /<legend>Tailscale port<\/legend>\s*<p>\{PORT_WHY\}<\/p>/,
  );
  assert.match(phone, /disabled=\{inUse\.includes\(choice\)\}/);
  assert.match(
    phone,
    /\? ' \(in use\)'\s*: choice === DEFAULT_PHONE_PORT\s*\? ' \(default\)'/,
  );
  assert.match(phone, /aria-label="Other Tailscale port"/);
  assert.match(phone, /: \{ action, port \}/);
  assert.match(phone, /\{ action, port, login: login\.trim\(\) \}/);
  assert.match(phone, /!portReady \|\|/);
  const macs = source('my-macs.tsx');
  assert.match(macs, /\(m\.local \|\| isPeerOrigin\(m\.url\)\)/);
  assert.doesNotMatch(macs, /ts\\\\\.net:8443\$/);
  assert.match(
    macs,
    /in <code>\.ts\.net<\/code> and its port, such as\{' '\}\s*<code>\.ts\.net:8443<\/code>/,
  );
  const setup = source('first-launch.tsx');
  assert.match(
    setup,
    /import \{ normalizeOrigin \} from '@\/lib\/phone-access';/,
  );
  assert.doesNotMatch(setup, /function normalizeOrigin/);
});
