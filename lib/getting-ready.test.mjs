import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  about,
  approveAddress,
  cardFor,
  codeExpiry,
  INSTALL_FAILED,
  newCodeRequest,
  onScreenFor,
  readSetupState,
  readyHeading,
  readyProgress,
  readyRows,
  retryRequest,
} from './getting-ready.ts';
import {
  earningsErrorShown,
  SETUP_CARD_PENDING,
  setupStepsTarget,
} from './darkbloom-setup.ts';

const NOW = 1_790_000_000;
const step = (id, status, extra = {}) => ({ id, status, ...extra });
// GET /api/darkbloom-setup (darkbloom_setup.state()) during a new Mac's setup.
const raw = (steps, extra = {}) => ({
  phase: 'working',
  mode: 'full',
  needs: { install: true, signin: true, download: true, start: true },
  requirements: { blocker: null },
  darkbloom: { installed: 'absent' },
  steps,
  failure: null,
  consent: {
    given: true,
    at: NOW - 60,
    model: 'gemma-4-26b-qat-4bit',
    choices: {
      openAtLogin: true,
      manager: true,
      keepLoaded: true,
      notifications: true,
    },
  },
  model: {
    id: 'gemma-4-26b-qat-4bit',
    name: 'Gemma 4 26B',
    sizeGB: 15.6,
    downloaded: false,
  },
  estimates: {},
  job: { running: true, kind: 'setup' },
  can: { agree: false, retry: false, newCode: false, cancel: true },
  removal: null,
  leaveAlone: null,
  checklist: null,
  at: NOW,
  ...extra,
});
const all = (overrides = {}) =>
  [
    'install',
    'signin',
    'download',
    'keepLoaded',
    'start',
    'approval',
    'manager',
  ].map(
    (id) =>
      overrides[id] ??
      step(id, 'todo', {
        estimateSeconds: {
          install: 120,
          signin: 60,
          download: 1251,
          start: 90,
          approval: 300,
        }[id],
      }),
  );

test('the state is read only when its shape is right', () => {
  const state = readSetupState(raw(all()));
  assert.equal(state.phase, 'working');
  assert.equal(state.steps.length, 7);
  assert.equal(state.model.name, 'Gemma 4 26B');
  assert.equal(state.manager, true);
  for (const bad of [
    null,
    [],
    { ...raw(all()), phase: 'x' },
    { ...raw(all()), steps: {} },
  ])
    assert.equal(readSetupState(bad), null);
  // Unknown steps and statuses are dropped, not shown.
  const odd = readSetupState(
    raw([
      step('install', 'exploded'),
      step('rm', 'done'),
      step('start', 'done'),
    ]),
  );
  assert.deepEqual(
    odd.steps.map((s) => s.id),
    ['start'],
  );
});

test('installing: a live bar and time left; the rest show their estimates', () => {
  const rows = readyRows(
    readSetupState(
      raw(
        all({
          install: step('install', 'active', {
            progress: 0.42,
            etaSeconds: 70,
            detail: 'Downloading Darkbloom and checking its signature.',
          }),
        }),
      ),
    ),
    NOW,
  );
  assert.deepEqual(
    rows.map((r) => r.id),
    ['install', 'signin', 'download', 'start', 'approval'],
  );
  assert.equal(rows[0].title, 'Installing Darkbloom');
  assert.equal(rows[0].progress, 0.42);
  assert.equal(rows[0].time, 'about 1 min left');
  assert.equal(rows[1].time, null); // it says when the browser opens instead
  assert.equal(rows[2].title, 'Download Gemma 4 26B (15.6 GB)');
  assert.equal(rows[2].time, 'about 21 min');
  assert.equal(rows[4].time, 'about 5 min');
  assert.match(rows[4].detail, /Then BloomGauge turns the Manager on\.$/);
  assert.equal(readyProgress(rows), '0 of 5 done');
});

test('signing in: the code and Open again, with its expiry', () => {
  const state = readSetupState(
    raw(
      all({
        install: step('install', 'done'),
        signin: step('signin', 'active', {
          code: 'WDJB-MJHT',
          url: 'https://console.darkbloom.dev/link',
          expiresAt: NOW + 14 * 60 + 10,
          detail: 'Approve this Mac in your browser. Code: WDJB-MJHT',
        }),
      }),
    ),
  );
  const row = readyRows(state, NOW)[1];
  assert.equal(row.code, 'WDJB-MJHT');
  assert.equal(row.url, 'https://console.darkbloom.dev/link');
  assert.equal(codeExpiry(row.expiresAt, NOW), 'The code expires in 15 min.');
  assert.equal(row.newCode, false);
  // Before Darkbloom prints the code.
  const early = readSetupState(raw(all({ signin: step('signin', 'active') })));
  assert.match(
    readyRows(early, NOW)[1].detail,
    /code appears here in a few seconds/,
  );
  // A code of another shape, or an address off Darkbloom, is never shown.
  const odd = readSetupState(
    raw(
      all({
        signin: step('signin', 'active', {
          code: '<b>x</b>',
          url: 'https://evil.test/link',
        }),
      }),
    ),
  );
  assert.deepEqual(
    [readyRows(odd, NOW)[1].code, readyRows(odd, NOW)[1].url],
    [null, null],
  );
});

test('an expired code: Get a new code (the download keeps going)', () => {
  const failed = readSetupState(
    raw(
      all({
        signin: step('signin', 'failed', {
          detail: 'The code expired. Get a new code to try again.',
          error: 'expired',
        }),
        download: step('download', 'active', {
          progress: 0.4,
          bytes: 6.26e9,
          totalBytes: 15.64e9,
          etaSeconds: 700,
        }),
      }),
      { can: { agree: false, retry: false, newCode: true, cancel: true } },
    ),
  );
  const rows = readyRows(failed, NOW);
  assert.equal(rows[1].newCode, true);
  assert.equal(rows[1].code, null);
  assert.equal(rows[2].amount, '6.3 of 15.6 GB');
  // Past its expiry on screen, before the backend says so: no stale code.
  const stale = readSetupState(
    raw(
      all({
        signin: step('signin', 'active', {
          code: 'WDJB-MJHT',
          expiresAt: NOW - 1,
        }),
      }),
    ),
  );
  const row = readyRows(stale, NOW)[1];
  assert.equal(row.code, null);
  assert.match(row.detail, /The code expired/);
  assert.deepEqual(newCodeRequest('id'), {
    action: 'new-code',
    requestId: 'id',
  });
});

test('downloading at 40%: bar, amount and time left', () => {
  const state = readSetupState(
    raw(
      all({
        install: step('install', 'done'),
        signin: step('signin', 'done'),
        download: step('download', 'active', {
          progress: 0.4,
          bytes: 6_256_000_000,
          totalBytes: 15_640_000_000,
          etaSeconds: 750,
          detail: 'Downloading Gemma 4 26B (15.6 GB).',
        }),
      }),
    ),
  );
  const row = readyRows(state, NOW)[2];
  assert.equal(row.title, 'Downloading Gemma 4 26B (15.6 GB)');
  assert.deepEqual(
    [row.progress, row.amount, row.time],
    [0.4, '6.3 of 15.6 GB', 'about 13 min left'],
  );
  assert.equal(readyProgress(readyRows(state, NOW)), '2 of 5 done');
});

test('waiting for approval: nothing to do, no countdown', () => {
  const state = readSetupState(
    raw(
      all({
        install: step('install', 'done'),
        signin: step('signin', 'done'),
        download: step('download', 'done'),
        start: step('start', 'done'),
        approval: step('approval', 'waiting', {
          detail:
            'Waiting for Darkbloom to approve this Mac. This usually takes minutes (it checks after 1 and 5 minutes, then every 10).',
        }),
      }),
      { phase: 'waiting-approval' },
    ),
  );
  const rows = readyRows(state, NOW);
  assert.equal(rows[4].title, 'Waiting for Darkbloom to approve this Mac');
  assert.equal(rows[4].time, null);
  assert.equal(readyHeading(state).title, 'Almost there');
  assert.equal(readyProgress(rows), '4 of 5 done');
});

test('a failed verification: the fail-closed message, Try again and Send report, never a command', () => {
  const state = readSetupState(
    raw(all({ install: step('install', 'failed', { error: 'signature' }) }), {
      phase: 'failed',
      failure: {
        step: 'install',
        code: 'signature',
        detail: 'Darkbloom’s signature didn’t match.',
        fallback: true,
        fallbackText: INSTALL_FAILED,
        report: { category: 'setup', context: 'setup' },
      },
      can: { agree: false, retry: true, newCode: false, cancel: false },
    }),
  );
  assert.equal(state.failure.fallback, true);
  assert.equal(
    INSTALL_FAILED,
    'BloomGauge couldn’t finish installing Darkbloom. Press Try again. If it keeps failing, press Send report.',
  );
  assert.equal(state.failure.fallbackText, INSTALL_FAILED);
  assert.ok(!('fallbackCommand' in state.failure));
  assert.equal(readyHeading(state).title, 'Setup stopped');
  assert.equal(state.can.retry, true);
  // The card never offers a command, whatever the reply carries.
  const other = readSetupState({
    ...raw([]),
    phase: 'failed',
    failure: { detail: 'x', fallback: true, fallbackCommand: 'rm -rf ~' },
  });
  assert.ok(!('fallbackCommand' in other.failure));
  const tsx = readFileSync(
    new URL('../components/dashboard/getting-ready.tsx', import.meta.url),
    'utf8',
  );
  // BloomGauge installs Darkbloom itself: no command, and not darkbloom.dev (its installer is a
  // Terminal command). The card's own buttons are the way on.
  assert.doesNotMatch(
    tsx,
    /Terminal|CopyCommand|fallbackCommand|darkbloom\.dev/,
  );
  assert.match(tsx, /failure\.fallbackText \|\| INSTALL_FAILED/);
  assert.match(tsx, /openSupportReport\('setup', 'setup'\)/);
  assert.deepEqual(retryRequest('id'), { action: 'retry', requestId: 'id' });
});

test('which card Overview shows', () => {
  const s = (extra) => readSetupState(raw(all(), extra));
  assert.equal(cardFor(null, true), 'checklist'); // the phone: no setup routes
  assert.equal(cardFor(null, false), 'none');
  assert.equal(cardFor(s({ phase: 'working' }), true), 'getting-ready');
  assert.equal(cardFor(s({ phase: 'failed' }), false), 'getting-ready');
  assert.equal(cardFor(s({ phase: 'paused' }), true), 'getting-ready');
  assert.equal(
    cardFor(s({ phase: 'waiting-approval' }), true),
    'getting-ready',
  );
  // Set up by hand (no consent here): the checklist, as before.
  assert.equal(
    cardFor(s({ phase: 'waiting-approval', consent: null }), true),
    'checklist',
  );
  // A Mac that served long ago isn't "getting ready" again when approval lapses.
  assert.equal(cardFor(s({ phase: 'waiting-approval' }), false), 'none');
  assert.equal(
    cardFor(s({ phase: 'consent', consent: null }), true),
    'consent',
  );
  assert.equal(
    cardFor(s({ phase: 'consent', mode: 'keep-earning', consent: null }), true),
    'checklist',
  );
  assert.equal(
    cardFor(s({ phase: 'blocked', requirements: { blocker: 'disk' } }), true),
    'consent',
  );
  assert.equal(
    cardFor(s({ phase: 'blocked', requirements: { blocker: 'macos' } }), true),
    'checklist',
  );
  assert.equal(
    cardFor(s({ phase: 'leave-alone', mode: 'leave-alone' }), true),
    'checklist',
  );
  assert.equal(cardFor(s({ phase: 'done' }), true), 'none'); // hands over once serving
  assert.equal(cardFor(s({ phase: 'removing' }), false), 'removing');
});

test('an updated Mac that has served gets no card (native/test_update_no_change.py)', () => {
  // Setup finished on an earlier BloomGauge, Darkbloom running and signed in: the checklist
  // card's rule is off (served), no consent was given. Whatever Darkbloom is doing at the
  // update (running, or stopped for a moment), Overview shows no setup card. Only a setup the
  // person agreed to (working, failed, paused) or Remove (removing) shows one on such a Mac.
  const s = (extra) => readSetupState(raw(all(), extra));
  for (const mode of [
    'keep-earning',
    'continue',
    'start-only',
    'full',
    'leave-alone',
    'checking',
  ])
    for (const phase of [
      'consent',
      'blocked',
      'checking',
      'waiting-approval',
      'done',
      'leave-alone',
    ]) {
      const state = s({ phase, mode, consent: null });
      assert.ok(state, `${phase}/${mode}`);
      assert.equal(cardFor(state, false), 'none', `${phase}/${mode}`);
      assert.notEqual(
        cardFor(state, true),
        'getting-ready',
        `${phase}/${mode}`,
      );
    }
  // A Mac serving through Darkbloom (keep-earning) never gets the consent, even unserved.
  assert.equal(
    cardFor(s({ phase: 'consent', mode: 'keep-earning', consent: null }), true),
    'checklist',
  );
});

test('plain words, and the approve page only on Darkbloom', () => {
  assert.equal(about(45), 'about 1 min');
  assert.equal(about(20), 'under a minute');
  assert.equal(about(2 * 3600 + 25 * 60), 'about 2 h 25 min');
  // Exactly the coordinator's two sign-in pages (device_auth.go), as App.swift allows.
  for (const good of [
    'https://console.darkbloom.dev/link',
    'https://api.darkbloom.dev/link',
  ])
    assert.equal(approveAddress(good), good);
  for (const bad of [
    'https://console.darkbloom.dev/link?code=1',
    'https://console.darkbloom.dev/link/',
    'https://console.darkbloom.dev/',
    'https://evil.darkbloom.dev/link',
    'http://api.darkbloom.dev/link',
    'https://api.darkbloom.dev:444/link',
    'https://darkbloom.dev.evil.test/link',
  ])
    assert.equal(approveAddress(bad), null);
  const swift = readFileSync(
    new URL('../native/App.swift', import.meta.url),
    'utf8',
  );
  assert.match(
    swift,
    /\["https:\/\/console\.darkbloom\.dev\/link","https:\/\/api\.darkbloom\.dev\/link"\]/,
  );
  const source =
    readFileSync(new URL('./getting-ready.ts', import.meta.url), 'utf8') +
    readFileSync(
      new URL('../components/dashboard/getting-ready.tsx', import.meta.url),
      'utf8',
    );
  assert.doesNotMatch(source, /\balarm\b/i);
});

test('each row says something its title doesn’t', () => {
  const signing = readSetupState(
    raw(
      all({
        install: step('install', 'done', {
          detail: 'Darkbloom 0.9.12 is installed and verified.',
        }),
        signin: step('signin', 'active', {
          code: 'WDJB-MJHT',
          detail: 'Approve this Mac in your browser. Code: WDJB-MJHT',
        }),
        download: step('download', 'active', {
          progress: 0.1,
          detail: 'Downloading Gemma 4 26B (15.6 GB).',
        }),
      }),
    ),
  );
  const rows = readyRows(signing, NOW);
  assert.equal(rows[0].detail, 'Darkbloom 0.9.12 is installed and verified.');
  assert.doesNotMatch(rows[1].detail, /WDJB-MJHT/); // the code has its own box
  assert.equal(rows[2].detail, 'It runs while you sign in.');
  for (const row of rows)
    assert.notEqual(row.detail.replace(/\.$/, ''), row.title);
  // A failure: the reason is at the top; the row says where it stopped.
  const failed = readSetupState(
    raw(
      all({ start: step('start', 'failed', { detail: 'Error: port in use' }) }),
      {
        phase: 'failed',
        failure: {
          step: 'start',
          code: 'failed',
          detail: 'Error: port in use',
          fallback: false,
        },
      },
    ),
  );
  assert.equal(readyRows(failed, NOW)[3].detail, 'Stopped at this step.');
  assert.equal(readyHeading(failed).line, 'Error: port in use');
});

test('an earning Mac reads the setup state once a minute, not every 2 s', () => {
  const tsx = readFileSync(
    new URL('../components/dashboard/getting-ready.tsx', import.meta.url),
    'utf8',
  );
  assert.match(tsx, /useSetupState\(active, !!setup\?\.show\)/);
  assert.match(tsx, /fast \? 2000 : 60000/);
  assert.match(
    tsx,
    /\['working', 'failed', 'paused', 'removing'\]\.includes\(state\.phase\)/,
  );
});

test('while Darkbloom is verified, sign-in says when the browser opens', () => {
  const installing = readSetupState(
    raw(
      all({
        install: step('install', 'active', { progress: 0.3, etaSeconds: 110 }),
      }),
    ),
  );
  assert.equal(
    readyRows(installing, NOW)[1].detail,
    'Your browser opens in about 2 min, once Darkbloom is verified.',
  );
  // Before the install starts, from its estimate; once installed, the usual line.
  assert.equal(
    readyRows(readSetupState(raw(all())), NOW)[1].detail,
    'Your browser opens in about 2 min, once Darkbloom is verified.',
  );
  const installed = readSetupState(
    raw(all({ install: step('install', 'done') })),
  );
  assert.doesNotMatch(readyRows(installed, NOW)[1].detail, /browser opens in/);
});

test('Overview’s area says which setup card is on screen (Earnings notice, setup link)', () => {
  const s = (extra) => readSetupState(raw(all(), extra));
  // What getting-ready.tsx publishes for a setup state and the snapshot's checklist rule.
  const onScreen = (state, unserved, checklistShown = unserved) =>
    onScreenFor(cardFor(state, unserved), false, checklistShown, true);
  const missingLogin =
    'No Darkbloom login found. Sign in using Darkbloom on this Mac.';
  // Andrew's spare-account test (Oct 1): a new Mac, BloomGauge setting Darkbloom up.
  const ready = onScreen(s({ phase: 'working' }), true);
  assert.deepEqual(ready, {
    card: 'getting-ready',
    openable: false,
    pending: false,
  });
  assert.equal(earningsErrorShown(missingLogin, ready, true), false);
  assert.equal(setupStepsTarget(ready), 'getting-ready');
  // Its consent, before agreeing.
  const consent = onScreen(s({ phase: 'consent', consent: null }), true);
  assert.equal(consent.card, 'consent');
  assert.equal(earningsErrorShown(missingLogin, consent, true), false);
  assert.equal(setupStepsTarget(consent), 'consent');
  // The checklist (a Darkbloom setup leaves alone): shown, or hidden by the person.
  const leftAlone = s({ phase: 'leave-alone', mode: 'leave-alone' });
  assert.equal(onScreen(leftAlone, true).card, 'checklist');
  assert.equal(
    earningsErrorShown(missingLogin, onScreen(leftAlone, true), true),
    false,
  );
  const hidden = onScreen(leftAlone, true, false);
  assert.deepEqual(hidden, { card: null, openable: true, pending: false });
  assert.equal(setupStepsTarget(hidden), 'checklist'); // opens it again
  // An existing user whose login went missing: no card, so the notice shows as before,
  // and its link opens the checklist with the sign-in command.
  for (const phase of ['consent', 'done', 'waiting-approval']) {
    const served = onScreen(
      s({ phase, mode: 'continue', consent: null }),
      false,
    );
    assert.deepEqual(
      served,
      { card: null, openable: true, pending: false },
      phase,
    );
    assert.equal(earningsErrorShown(missingLogin, served, false), true, phase);
    assert.equal(setupStepsTarget(served), 'checklist', phase);
  }
  // Removing Darkbloom: nothing to land on, so no link; the notice isn't hidden.
  const removing = onScreen(s({ phase: 'removing' }), false);
  assert.equal(setupStepsTarget(removing), null);
  assert.equal(earningsErrorShown(missingLogin, removing, false), true);
  // No checklist data in the snapshot: nothing opens.
  assert.equal(
    setupStepsTarget(onScreenFor('none', false, false, false)),
    null,
  );
  // The first read (or Darkbloom's signature check): nothing on screen yet.
  assert.deepEqual(
    onScreenFor('getting-ready', true, false, true),
    SETUP_CARD_PENDING,
  );
});
