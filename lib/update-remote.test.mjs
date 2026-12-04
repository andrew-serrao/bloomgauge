import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  UPDATE_INSTALL_ACTION,
  UPDATE_INSTALL_PATH,
  phoneUpdateCard,
  phoneUpdateWords,
  readPhoneUpdate,
  refusalOf,
} from './update-remote.ts';

const view = (change = {}) => ({
  remote: true,
  waiting: true,
  status: 'ready-to-install',
  waitingHours: 30,
  asked: false,
  ...change,
});

test('the route and action header match the collector', () => {
  const route = readFileSync(
    new URL('../native/update_remote.py', import.meta.url),
    'utf8',
  );
  assert.ok(route.includes(`PATH = '${UPDATE_INSTALL_PATH}'`));
  assert.ok(route.includes(`ACTION = '${UPDATE_INSTALL_ACTION}'`));
});

test('reads only the collector phone view shape', () => {
  assert.deepEqual(readPhoneUpdate(view()), view());
  assert.deepEqual(
    readPhoneUpdate(view({ status: null, waiting: false, waitingHours: null })),
    view({ status: null, waiting: false, waitingHours: null }),
  );
  for (const bad of [
    null,
    [],
    'waiting',
    view({ remote: 'yes' }),
    view({ waiting: 1 }),
    view({ asked: null }),
    view({ status: 'downloading' }),
    view({ waitingHours: -1 }),
    view({ waitingHours: 1.5 }),
    view({ waitingHours: 10000 }),
  ])
    assert.equal(readPhoneUpdate(bad), null, JSON.stringify(bad));
});

test('the card shows only on the phone, only while an update waits or installs', () => {
  assert.equal(phoneUpdateCard(null), null);
  assert.equal(phoneUpdateCard(view({ remote: false })), null, 'the Mac has its own panel');
  assert.equal(
    phoneUpdateCard(view({ waiting: false, status: 'up-to-date', waitingHours: null })),
    null,
  );
  assert.deepEqual(phoneUpdateCard(view()), {
    title: 'An update is waiting on this Mac',
    line: phoneUpdateWords.body,
    canInstall: true,
  });
  assert.deepEqual(phoneUpdateCard(view({ asked: true })), {
    title: phoneUpdateWords.title,
    line: phoneUpdateWords.asked,
    canInstall: false,
  });
  assert.deepEqual(
    phoneUpdateCard(view({ waiting: false, status: 'installing', waitingHours: null })),
    { title: phoneUpdateWords.title, line: phoneUpdateWords.installing, canInstall: false },
  );
  assert.equal(phoneUpdateCard(view({ status: 'blocked' })).line, phoneUpdateWords.postponed);
  const refused = 'A model switch is in progress. Let it finish, then try the update again.';
  assert.deepEqual(phoneUpdateCard(view(), refused), {
    title: phoneUpdateWords.title,
    line: refused,
    canInstall: true,
  });
});

test('plain words: no Terminal, no optimizer, Darkbloom keeps running', () => {
  for (const words of Object.values(phoneUpdateWords)) {
    assert.doesNotMatch(words, /terminal|optimi[sz]er|darkbloom (command|cli)/i);
  }
  for (const key of ['body', 'asked', 'installing'])
    assert.match(phoneUpdateWords[key], /Darkbloom keeps running\.$/);
  assert.equal(phoneUpdateWords.button, 'Install now');
});

test('refusal words come from the reply, bounded', () => {
  assert.equal(refusalOf({ error: ' No update is waiting on this Mac. ' }), 'No update is waiting on this Mac.');
  for (const bad of [null, [], { error: 3 }, { error: '' }, { error: 'x'.repeat(301) }])
    assert.equal(refusalOf(bad), null);
});

test('Overview places the card after the location notice', () => {
  const page = readFileSync(new URL('../app/page.tsx', import.meta.url), 'utf8');
  assert.ok(page.includes("import { PhoneUpdateNotice } from '@/components/dashboard/phone-update';"));
  assert.ok(
    page.indexOf('<AppLocationNotice />') < page.indexOf('<PhoneUpdateNotice'),
  );
  const card = readFileSync(
    new URL('../components/dashboard/phone-update.tsx', import.meta.url),
    'utf8',
  );
  assert.ok(card.includes("body: JSON.stringify({ action: 'install' })"));
  assert.ok(card.includes("'X-Bloom-Action': UPDATE_INSTALL_ACTION"));
  assert.ok(card.includes("useOverviewCard('phone-update', !!card)"));
});
