import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  cancelRequest,
  loginNotice,
  loginProblem,
  PHONE_SIGNIN,
  readSignInView,
  SIGNIN_ACTION,
  SIGNIN_LABEL,
  SIGNIN_PATH,
  signInActions,
  signInExpiry,
  signInLine,
  startRequest,
} from './darkbloom-signin.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
// The collector's own words (native/collector.py), so this follows any rewording.
const collector = read('../native/collector.py');
const expired = /'(Login expired\.[^']*)'/.exec(collector)[1];
const missing = /'(No Darkbloom login found\.[^']*)'/.exec(collector)[1];

const run = (fields = {}) => ({
  id: 'r1',
  status: 'working',
  step: 'signin',
  detail: null,
  code: null,
  url: null,
  expiresAt: null,
  error: null,
  outcome: null,
  retry: false,
  startedAt: 1,
  endedAt: null,
  ...fields,
});

test('only a missing or expired login is a login problem', () => {
  assert.equal(loginProblem(missing), 'missing');
  assert.equal(loginProblem(expired), 'expired');
  for (const other of [
    null,
    undefined,
    '',
    'Could not reach Darkbloom; retrying automatically.',
    'Darkbloom returned HTTP 500; retrying automatically.',
    'The earnings response could not be read; retrying automatically.',
  ])
    assert.equal(loginProblem(other), null, String(other));
});

test('the notice never sends anyone to Terminal or the Darkbloom app', () => {
  // Andrew (Oct 1): the phone says where the button is, in these words.
  assert.equal(
    PHONE_SIGNIN,
    'Sign in again from BloomGauge on your Mac (Earnings → Overview → Sign in to Darkbloom).',
  );
  assert.equal(
    loginNotice('expired', 'phone'),
    `Your Darkbloom login expired. ${PHONE_SIGNIN}`,
  );
  assert.equal(
    loginNotice('missing', 'phone'),
    `No Darkbloom login found. ${PHONE_SIGNIN}`,
  );
  assert.equal(loginNotice('expired', 'mac'), 'Your Darkbloom login expired.');
  assert.equal(
    loginNotice('missing', 'mac'),
    'No Darkbloom login found on this Mac.',
  );
  for (const problem of ['missing', 'expired'])
    for (const place of ['mac', 'phone', 'neutral'])
      assert.doesNotMatch(
        loginNotice(problem, place),
        /Terminal|darkbloom login|Darkbloom app/,
      );
  assert.equal(SIGNIN_LABEL, 'Sign in to Darkbloom');
  // The Guide says the same, with no Terminal.
  const guide = read('./guide-content.ts');
  const fixes = /id: 'login',[\s\S]*?fixes: \[([\s\S]*?)\],/.exec(guide)[1];
  assert.match(
    fixes,
    /press Sign in to Darkbloom in the Earnings notice on Overview/,
  );
  assert.doesNotMatch(
    fixes,
    /Terminal'|in Terminal|darkbloom login|Darkbloom app/,
  );
});

test('the view is checked before anything shows', () => {
  assert.equal(readSignInView(null), null);
  assert.equal(readSignInView({ login: 'missing' }), null); // no offer
  const view = readSignInView({
    login: 'expired',
    offer: true,
    reason: null,
    running: true,
    run: run({ code: 'WDJB-MJHT', url: 'https://console.darkbloom.dev/link' }),
    at: 5,
  });
  assert.equal(view.login, 'expired');
  assert.equal(view.run.code, 'WDJB-MJHT');
  assert.equal(view.run.url, 'https://console.darkbloom.dev/link');
  // A code that isn't Darkbloom's, or another site, is dropped.
  const bad = readSignInView({
    offer: false,
    login: 'stolen',
    run: run({
      code: '<b>x</b>',
      url: 'https://evil.example/link',
      step: 'rm',
    }),
  });
  assert.equal(bad.login, null);
  assert.equal(bad.run.code, null);
  assert.equal(bad.run.url, null);
  assert.equal(bad.run.step, null);
  assert.equal(
    readSignInView({ offer: true, run: { id: 'x', status: 'odd' } }).run,
    null,
  );
});

test('the requests: start and cancel with a request id, the route’s own action header', () => {
  assert.deepEqual(startRequest('id-1'), {
    action: 'start',
    requestId: 'id-1',
  });
  assert.deepEqual(cancelRequest('id-2'), {
    action: 'cancel',
    requestId: 'id-2',
  });
  assert.equal(SIGNIN_PATH, '/api/darkbloom-setup/signin');
  assert.equal(SIGNIN_ACTION, 'darkbloom-signin');
  const backend = read('../native/darkbloom_setup.py');
  assert.ok(backend.includes(`SIGNIN_PATH = '${SIGNIN_PATH}'`));
  assert.ok(backend.includes(`SIGNIN_ACTION = '${SIGNIN_ACTION}'`));
});

test('the panel: setup’s own words while it waits for the browser, then the Mac’s', () => {
  assert.equal(
    signInLine(run()),
    'Opening your browser. The code appears here in a few seconds.',
  );
  assert.match(
    signInLine(run({ code: 'WDJB-MJHT' })),
    /check that it shows this code/,
  );
  assert.equal(
    signInLine(run({ step: 'check' })),
    'Checking your Darkbloom login…',
  );
  const done = run({
    status: 'done',
    step: 'restart',
    detail: 'Signed in. Darkbloom restarted with the new login.',
  });
  assert.equal(signInLine(done), done.detail);
  assert.deepEqual(signInActions(run(), true), {
    cancel: true,
    again: null,
    close: false,
  });
  assert.equal(signInActions(run({ step: 'restart' }), true).cancel, false);
  assert.deepEqual(signInActions(done, false), {
    cancel: false,
    again: null,
    close: true,
  });
  const expiredCode = run({ status: 'failed', error: 'expired' });
  assert.equal(signInActions(expiredCode, true).again, 'Get a new code');
  assert.equal(
    signInActions(run({ status: 'failed', error: 'failed', retry: true }), true)
      .again,
    'Try again',
  );
  // Nothing to try again when the Mac doesn't offer it (signed in meanwhile).
  assert.equal(signInActions(expiredCode, false).again, null);
  assert.equal(
    signInExpiry(1000 + 14 * 60, 1000),
    'The code expires in 14 min.',
  );
  assert.equal(signInExpiry(999, 1000), null);
});

test('the Earnings notice and Why not earning? show it; the phone gets no button', () => {
  const page = read('../app/page.tsx');
  assert.match(
    page,
    /<DarkbloomSignIn\s+error=\{earningsNotice \? e\?\.error : null\}\s+confirmed=\{!!e\?\.updatedAt\}\s+\/>/,
  );
  // Other earnings errors keep the plain notice.
  assert.match(page, /earningsNotice && !loginProblem\(e\.error\) &&/);
  const why = read('../components/dashboard/guardian-why.tsx');
  assert.match(why, /<DarkbloomSignIn source="why" \/>/);
  const card = read('../components/dashboard/darkbloom-signin.tsx');
  // The phone listener answers 404 (setup is Mac-only): its notice has no button.
  assert.match(card, /response\.status === 404 \|\| response\.status === 403/);
  const phone = /if \(view === 'phone'\)\s*return \(([\s\S]*?)\);/.exec(
    card,
  )[1];
  assert.match(phone, /loginNotice\(problem, 'phone'\)/);
  assert.doesNotMatch(phone, /<button/);
  // The button only when the Mac offers it.
  assert.match(card, /if \(!mac\?\.offer\)/);
  assert.match(card, /\{busy \? 'Starting…' : SIGNIN_LABEL\}/);
});
