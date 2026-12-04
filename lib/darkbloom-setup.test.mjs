import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  checklistIntro,
  checklistProgress,
  darkbloomChecklist,
  earningsErrorShown,
  MISSING_LOGIN,
  readDarkbloomSetup,
  SETUP_CARD_PENDING,
  SETUP_REQUEST_SECONDS,
  setupCardScreen,
  setupStepsTarget,
  showDarkbloomSetup,
  takeSetupRequest,
} from './darkbloom-setup.ts';

const none = {
  installed: false,
  signedIn: false,
  modelDownloaded: false,
  started: false,
  approved: false,
};
const gemma = {
  id: 'gemma-4-26b-qat-4bit',
  name: 'Gemma 4 26B',
  sizeGB: 15.6,
  downloaded: false,
};

test('the snapshot part is checked before it is shown', () => {
  assert.deepEqual(
    readDarkbloomSetup({
      show: true,
      steps: none,
      model: gemma,
      macOS: '27.0',
    }),
    {
      show: true,
      steps: none,
      model: gemma,
      macOS: '27.0',
    },
  );
  for (const bad of [
    null,
    undefined,
    [],
    { show: 'yes', steps: none },
    { show: true },
    { show: true, steps: [] },
    { show: true, steps: { ...none, approved: 'no' } },
    { show: true, steps: { installed: true } },
  ])
    assert.equal(readDarkbloomSetup(bad), null, JSON.stringify(bad));
  // Extra fields from a newer collector are dropped, not shown; no model is fine.
  assert.deepEqual(
    readDarkbloomSetup({ show: false, steps: { ...none, extra: 1 }, x: 2 }),
    { show: false, steps: none, model: null, macOS: null },
  );
  // A model id that isn't safe to paste into a shell is dropped.
  for (const id of ['x; rm -rf ~', '$(id)', 'a b', '`id`', '-rf', ''])
    assert.equal(
      readDarkbloomSetup({ show: true, steps: none, model: { ...gemma, id } })
        .model,
      null,
      id,
    );
  assert.equal(
    readDarkbloomSetup({
      show: true,
      steps: none,
      model: { ...gemma, sizeGB: -1 },
    }).model,
    null,
  );
});

test('no Terminal or darkbloom commands anywhere on the card (Andrew, Oct 1)', () => {
  const card = readFileSync(
    new URL('../components/dashboard/darkbloom-setup.tsx', import.meta.url),
    'utf8',
  );
  const words = [
    checklistIntro(false, true),
    checklistIntro(false, false),
    checklistIntro(true, true),
    ...[
      none,
      { ...none, installed: true },
      { ...none, installed: true, signedIn: true, modelDownloaded: true },
    ].flatMap((steps) =>
      [gemma, null].flatMap((model) =>
        darkbloomChecklist(steps, model, true).flatMap((r) => [
          r.title,
          r.detail,
          ...Object.keys(r),
        ]),
      ),
    ),
  ];
  for (const text of [...words, card])
    assert.doesNotMatch(
      text,
      /Terminal|CopyCommand|curl |install\.sh|\bdarkbloom (?:login|start|models|status)\b|~\/\.darkbloom/,
    );
  assert.equal(checklistIntro(false, true), 'Each step ticks by itself.');
  assert.equal(
    checklistIntro(false, false),
    'Set it up in BloomGauge on your Mac. Each step ticks by itself.',
  );
  assert.equal(
    checklistIntro(true, true),
    'Update macOS first; then BloomGauge sets Darkbloom up for you.',
  );
  // The in-app actions instead: Software Update, and Sign in to Darkbloom where it can run.
  assert.match(card, /row\.id === 'macos' && <SoftwareUpdate tone="card" \/>/);
  assert.match(card, /<DarkbloomSignIn source="why" \/>/);
});

test('nothing installed: four steps, the model named', () => {
  const rows = darkbloomChecklist(none, gemma);
  assert.deepEqual(
    rows.map((r) => r.id),
    ['installed', 'signedIn', 'running', 'approved'],
  );
  assert.ok(rows.every((r) => !r.done));
  assert.equal(rows[2].title, 'Download and start Gemma 4 26B (15.6 GB)');
  assert.ok(rows.every((r) => !`${r.title} ${r.detail}`.includes(gemma.id)));
  assert.match(rows[2].detail, /often takes 10–60 minutes/);
  assert.ok(rows.every((r) => !('command' in r)));
  assert.equal(
    darkbloomChecklist(none, null)[2].title,
    'Download and start a model',
  );
  assert.equal(checklistProgress(none), '0 of 4 done');
});

test('half done: the ticked steps', () => {
  const steps = { ...none, installed: true, signedIn: true };
  const rows = darkbloomChecklist(steps, gemma);
  assert.deepEqual(
    rows.filter((r) => r.done).map((r) => r.id),
    ['installed', 'signedIn'],
  );
  assert.equal(rows[2].title, 'Download and start Gemma 4 26B (15.6 GB)');
  assert.equal(checklistProgress(steps), '2 of 4 done');
});

test('downloading and starting are one step: done once Darkbloom runs', () => {
  const downloaded = darkbloomChecklist(
    { ...none, installed: true, signedIn: true, modelDownloaded: true },
    { ...gemma, downloaded: true },
  );
  assert.equal(downloaded[2].title, 'Start Gemma 4 26B');
  assert.equal(downloaded[2].done, false);
  const running = darkbloomChecklist({
    installed: true,
    signedIn: true,
    modelDownloaded: true,
    started: true,
    approved: false,
  });
  assert.equal(running[2].done, true);
  assert.equal(
    checklistProgress({ ...none, started: true, installed: true }),
    '2 of 4 done',
  );
});

test('every step says what it does in plain words, and waits say how long', () => {
  for (const steps of [
    none,
    { ...none, installed: true, signedIn: true, modelDownloaded: true },
  ])
    for (const row of darkbloomChecklist(steps)) {
      assert.ok(row.detail.length > 10 && row.detail.length < 240, row.id);
      assert.doesNotMatch(row.detail, /alarm|daemon|auth_token|MDM/i);
    }
  const text = darkbloomChecklist(none)
    .map((r) => r.detail)
    .join(' ');
  assert.match(text, /About a minute/);
  assert.match(text, /10–60 minutes/);
  assert.match(text, /few minutes, sometimes a few hours/);
});

test('the Overview shows the card instead of a bare “Provider offline”', () => {
  const page = readFileSync(
    new URL('../app/page.tsx', import.meta.url),
    'utf8',
  );
  // Overview's Darkbloom area: Getting ready, the consent, or this checklist card.
  assert.match(page, /<DarkbloomSetupArea/);
  const area = readFileSync(
    new URL('../components/dashboard/getting-ready.tsx', import.meta.url),
    'utf8',
  );
  assert.match(area, /<DarkbloomSetupCard/);
  const card = readFileSync(
    new URL('../components/dashboard/darkbloom-setup.tsx', import.meta.url),
    'utf8',
  );
  assert.match(card, /Finish setting up Darkbloom/);
  assert.match(card, /close this window/);
});

test('“See the setup steps” opens Overview, then asks the card to show', async () => {
  const { showDarkbloomSetup, SHOW_DARKBLOOM_SETUP_EVENT, seeSetupSteps } =
    await import('./darkbloom-setup.ts');
  assert.equal(seeSetupSteps, 'See the setup steps');
  const calls = [];
  const scope = {
    setTimeout: (fn) => {
      calls.push('later');
      fn();
    },
    dispatchEvent: (event) => {
      calls.push(`event:${event.type}`);
      return true;
    },
  };
  showDarkbloomSetup((screen) => calls.push(`navigate:${screen}`), scope);
  assert.deepEqual(calls, [
    'navigate:overview',
    'later',
    `event:${SHOW_DARKBLOOM_SETUP_EVENT}`,
  ]);
  // The card on screen answers once.
  assert.equal(takeSetupRequest(), true);
  assert.equal(takeSetupRequest(), false);
});

test('every “Darkbloom needs setup” says how, with a link to the card', () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
  const manual = read('../components/dashboard/manual-model.tsx');
  assert.match(manual, /'Not set up'/);
  assert.match(
    manual,
    /provider\?\.status === 'unavailable' && \([\s\S]{0,400}<SetupStepsLink \/>/,
  );
  // 1.62 redesign (DESIGN.md §2 rule 4, §4): while Darkbloom isn't set up (Overview's setup card,
  // or Darkbloom can't be read), the Models card, and the Manager card in Manager mode, show one
  // line with the link instead of controls that can't work; the model controls aren't mounted.
  const control = read('../components/dashboard/optimizer-control.tsx');
  assert.match(control, /<ManualModelControl/);
  assert.match(
    control,
    /const notSetUp =\s*setupCard\.card !== null \|\|\s*manualState\?\.providerControl\.status === 'unavailable' \|\|\s*\(!stale && state\?\.automatic\.blocker\?\.code === 'provider-setup'\);\s*if \(notSetUp\)\s*return \(/,
  );
  const setupFirst = control.slice(
    control.indexOf('if (notSetUp)'),
    control.indexOf('\n  return (', control.indexOf('if (notSetUp)')),
  );
  assert.equal(
    setupFirst.match(
      /Available once Darkbloom is set up\. <SetupStepsLink \/>/g,
    )?.length,
    2,
  );
  assert.match(setupFirst, /<StdCard title="Models"[\s\S]*?id="controls"/);
  assert.match(
    setupFirst,
    /mode59 === 'manager' && \(\s*<StdCard title="Manager"/,
  );
  assert.doesNotMatch(setupFirst, /<ConfirmBar|<ManagerChoices|<button/);
  assert.match(
    manual,
    /Available once Darkbloom is set up\. <SetupStepsLink \/>/,
  );
  assert.match(
    control,
    /blocker\?\.code !== 'provider-setup' && \(\s*<p className="footnote">Download a supported model in Darkbloom\.<\/p>/,
  );
  // The backend's own "Set up Darkbloom" blocker comes from the same failed launch-agent read
  // as the model controls' 'unavailable' (provider_control inspect).
  const backend = read('../native/optimizer_control.py');
  assert.ok(
    backend.includes(
      "provider_issue = 'Set up Darkbloom on this Mac, then refresh its status.'",
    ),
  );
  assert.ok(
    backend.includes(
      "blocker = {'code': 'provider-setup', 'action': 'controller'}",
    ),
  );
  // A missing login: Sign in to Darkbloom when BloomGauge can run it (darkbloom-signin.tsx),
  // else the setup card's steps.
  const page = read('../app/page.tsx');
  assert.match(
    page,
    /<DarkbloomSignIn\s+error=\{earningsNotice \? e\?\.error : null\}/,
  );
  const signIn = read('../components/dashboard/darkbloom-signin.tsx');
  assert.match(
    signIn,
    /problem === 'missing' && \([\s\S]{0,60}<SetupStepsLink \/>/,
  );
  // The card answers the link even once hidden or already served.
  const card = read('../components/dashboard/darkbloom-setup.tsx');
  assert.match(card, /addEventListener\(SHOW_DARKBLOOM_SETUP_EVENT/);
  assert.match(card, /\(setup\.show \|\| requested > 0\) && !hidden/);
  assert.match(card, /scrollIntoView/);
});

test('on macOS 26 without Darkbloom, the card says to update macOS first', async () => {
  const { updateMacFirst, readDarkbloomSetup: read } =
    await import('./darkbloom-setup.ts');
  const view = (macOS, steps = none) =>
    read({ show: true, steps, model: gemma, macOS });
  assert.equal(updateMacFirst(view('26.6')), true);
  assert.equal(updateMacFirst(view('15.4')), true);
  assert.equal(updateMacFirst(view('27.0')), false);
  assert.equal(updateMacFirst(view(null)), false);
  assert.equal(
    updateMacFirst(view('26.6', { ...none, installed: true })),
    false,
  );
  assert.equal(view('26.6; rm').macOS, null);
  const rows = darkbloomChecklist(none, gemma, true);
  assert.equal(rows[0].id, 'macos');
  assert.equal(rows[0].title, 'Update to macOS 27 first');
  assert.match(rows[0].detail, /device-management profile/);
  assert.equal(checklistProgress(none, true), '0 of 5 done');
  const card = readFileSync(
    new URL('../components/dashboard/darkbloom-setup.tsx', import.meta.url),
    'utf8',
  );
  // The update button sits in the step; the intro says BloomGauge sets Darkbloom up after it.
  assert.match(card, /checklistIntro\(updateFirst, inApp\)/);
  assert.match(card, /row\.id === 'macos' && <SoftwareUpdate tone="card" \/>/);
});

test('a display name that isn’t plain text is dropped (the id is used)', () => {
  const read = (name) =>
    readDarkbloomSetup({ show: true, steps: none, model: { ...gemma, name } })
      .model;
  assert.equal(read('Gemma 4 26B').name, 'Gemma 4 26B');
  for (const bad of ['<b>x</b>', 'a\nb', '', 'x'.repeat(81), 7])
    assert.equal(read(bad).name, undefined, String(bad));
});

// Andrew (Oct 1, spare-account test): "Earnings: No Darkbloom login found … See the setup
// steps" sat above "Getting this Mac ready to earn", and the link did nothing.
const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
// The collector's own words (native/collector.py), so this follows any rewording.
const missingLogin = /'(No Darkbloom login found\.[^']*)'/.exec(
  read('../native/collector.py'),
)[1];
const shows = (card) => ({ card, openable: false, pending: false });

test('a new Mac’s missing login isn’t repeated above its setup card', () => {
  assert.ok(missingLogin.startsWith(MISSING_LOGIN));
  for (const card of ['getting-ready', 'consent', 'checklist']) {
    assert.equal(earningsErrorShown(missingLogin, shows(card), true), false);
    // Getting ready on a Mac that served before a removal: the card says it there too.
    assert.equal(earningsErrorShown(missingLogin, shows(card), false), false);
  }
  // While Overview first reads a new Mac's setup: its card is seconds away, no flash.
  assert.equal(
    earningsErrorShown(missingLogin, SETUP_CARD_PENDING, true),
    false,
  );
  // Every other earnings error still shows beside a setup card.
  for (const error of [
    'Login expired. Sign in again using Darkbloom.',
    'Could not reach Darkbloom; retrying automatically.',
  ])
    assert.equal(earningsErrorShown(error, shows('getting-ready'), true), true);
  assert.equal(earningsErrorShown(null, shows(null), true), false);
  // The page asks before it shows the notice.
  const page = read('../app/page.tsx');
  assert.match(
    page,
    /const earningsNotice = earningsErrorShown\(\s*e\?\.error,\s*setupCard,\s*!!darkbloomSetup\?\.show,\s*\);/,
  );
  assert.match(
    page,
    /\{e\?\.error && earningsNotice && !loginProblem\(e\.error\) && \(\s*<div role="status" className="notice">\s*Earnings: \{earningsNoticeText\(e\)\}/,
  );
});

test('an existing user who lost the login still gets the notice and its link', () => {
  // A Mac that served before: no setup card, the checklist opens on request.
  const served = { card: null, openable: true, pending: false };
  assert.equal(earningsErrorShown(missingLogin, served, false), true);
  assert.equal(setupStepsTarget(served), 'checklist'); // with the sign-in command
  // No waiting for a card that won't come: shown before Overview's first read too.
  assert.equal(
    earningsErrorShown(missingLogin, SETUP_CARD_PENDING, false),
    true,
  );
  // A new Mac whose card the person hid: nothing on screen says it, so the notice does.
  assert.equal(earningsErrorShown(missingLogin, served, true), true);
});

test('“See the setup steps” lands on the card on screen, or isn’t shown', () => {
  assert.equal(setupStepsTarget(shows('getting-ready')), 'getting-ready');
  assert.equal(setupStepsTarget(shows('consent')), 'consent');
  assert.equal(setupStepsTarget(shows('checklist')), 'checklist');
  // Overview still reading: the card that appears answers.
  assert.equal(setupStepsTarget(SETUP_CARD_PENDING), 'pending');
  // Nothing to land on (Removing, no checklist data): no dead link.
  assert.equal(setupStepsTarget(shows(null)), null);
  const card = read('../components/dashboard/darkbloom-setup.tsx');
  assert.match(
    card,
    /const target = setupStepsTarget\(useSetupCardOnScreen\(\)\);\s*if \(!target\) return null;/,
  );
  // Each card answers the press: it scrolls into view and takes focus.
  assert.match(
    card,
    /scrollIntoView\(\{ block: 'start', behavior: 'smooth' \}\);/,
  );
  assert.match(card, /card\.focus\(\{ preventScroll: true \}\);/);
  assert.match(
    card,
    /if \(requested\) requestAnimationFrame\(\(\) => landOnSetupCard\(card\.current\)\);/,
  );
  const ready = read('../components/dashboard/getting-ready.tsx');
  assert.match(
    ready,
    /const answerRef = useSetupStepsAnswer\(\);[\s\S]*<section\s+ref=\{answerRef\}\s+className=\{`panel darkbloom-setup darkbloom-ready/,
  );
  const consent = read('../components/dashboard/darkbloom-consent.tsx');
  assert.match(
    consent,
    /<section\s+ref=\{answerRef\}\s+className="panel darkbloom-setup"\s+aria-labelledby="darkbloom-consent-title"/,
  );
  // Overview's area says what's on screen; the checklist says whether it shows.
  assert.match(ready, /setupCardScreen\.set\(\{ card, openable, pending \}\);/);
  assert.equal(ready.match(/onShown=\{setChecklistShown\}/g)?.length, 2);
});

test('a press waits a few seconds for its card, and is answered once', () => {
  const scope = { setTimeout: (fn) => fn(), dispatchEvent: () => true };
  const screens = [];
  showDarkbloomSetup((screen) => screens.push(screen), scope, 1000);
  assert.deepEqual(screens, ['overview']);
  assert.equal(takeSetupRequest(2500), true); // the card appeared after Overview's read
  assert.equal(takeSetupRequest(2600), false);
  showDarkbloomSetup(() => {}, scope, 1000);
  assert.equal(takeSetupRequest(1000 + SETUP_REQUEST_SECONDS * 1000), false); // too late
  assert.equal(takeSetupRequest(1000), false); // and gone
});

test('what’s on screen is one shared value, announced only when it changes', () => {
  const seen = [];
  const stop = setupCardScreen.subscribe(() =>
    seen.push(setupCardScreen.get()),
  );
  try {
    assert.deepEqual(setupCardScreen.get(), SETUP_CARD_PENDING);
    setupCardScreen.set(shows('getting-ready'));
    setupCardScreen.set(shows('getting-ready')); // same: no news
    setupCardScreen.set(SETUP_CARD_PENDING);
    assert.deepEqual(
      seen.map((s) => s.card),
      ['getting-ready', null],
    );
  } finally {
    stop();
    setupCardScreen.set(SETUP_CARD_PENDING);
  }
});
