import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  agreement,
  backLabel,
  changeLabel,
  earningsLink,
  chooserNew,
  chooserTitle,
  chooserViewer,
  EXISTING_PROVIDER_KEEP_EARNING_TICKED,
  existingButton,
  existingOptionsLine,
  existingProviderPress,
  existingStatusLine,
  existingTitle,
  flowCountInputs,
  locationStep,
  setupFlow,
  signInLabel,
  viewerBody,
  viewerConnect,
  viewerHelp,
  viewerIneligible,
  viewerSkip,
  viewerTitle,
  whyLabel,
} from './setup-flow.ts';
import { MIN_MEMORY_GB } from './setup-requirements.ts';
import { mainButton } from './setup-counts.ts';
import { consentText, usageDataLine } from './setup-defaults.ts';
import { agreeAndSetUp } from './darkbloom-consent.ts';

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const firstLaunch = () => source('../components/dashboard/first-launch.tsx');
const words = (...texts) =>
  texts
    .join(' ')
    .split(/\s+/)
    .filter((w) => /[A-Za-z0-9]/.test(w)).length;

test('the routing table: detection picks the flow, never the link', () => {
  // Darkbloom on this Mac (signed in or not, verified or not): A, no chooser.
  assert.equal(
    setupFlow({ darkbloomInstalled: true, canEarn: true }),
    'existing',
  );
  assert.equal(
    setupFlow({ darkbloomInstalled: true, canEarn: false }),
    'existing',
  );
  // No Darkbloom, a Mac that can earn: the chooser (B or C).
  assert.equal(
    setupFlow({ darkbloomInstalled: false, canEarn: true }),
    'chooser',
  );
  // No Darkbloom, a Mac that can't: the viewer, directly.
  assert.equal(
    setupFlow({ darkbloomInstalled: false, canEarn: false }),
    'viewer',
  );
  // The page has no ?flow= hint and nothing reads one.
  assert.doesNotMatch(firstLaunch(), /flow=|searchParams|location\.search/);
});

test('flow A: one press completes BloomGauge’s setup and changes nothing in Darkbloom', () => {
  // The default, pending Andrew's answer: watch only. One constant flips both lines.
  assert.equal(EXISTING_PROVIDER_KEEP_EARNING_TICKED, false);
  const press = existingProviderPress({
    managerTicked: EXISTING_PROVIDER_KEEP_EARNING_TICKED,
    keepLoadedTicked: EXISTING_PROVIDER_KEEP_EARNING_TICKED,
  });
  assert.deepEqual(press, {
    agreeToSetup: false,
    manager: false,
    keepLoaded: false,
  });
  // Ticked under Change, the press carries the ticks; in-app setup still never runs.
  assert.deepEqual(
    existingProviderPress({ managerTicked: true, keepLoadedTicked: true }),
    { agreeToSetup: false, manager: true, keepLoaded: true },
  );
  const tsx = firstLaunch();
  // In-app setup ("Agree and set up", the Darkbloom consent) only in flow B.
  assert.match(
    tsx,
    /const inApp = flow === 'new' && offerSetup && setsUpDarkbloom\(consent\);/,
  );
  const finish = tsx.slice(
    tsx.indexOf('async function finish()'),
    tsx.indexOf('async function signIn()'),
  );
  assert.match(
    finish,
    /if \(inApp && consent && !agreed\.current && !data\?\.preview && !press\)/,
  );
  // The one press: today's complete, with the flow it came from.
  assert.match(
    finish,
    /action: 'complete',\s*understood: true,\s*manager: viewer \? false : managerOn,\s*flow: flow \?\? 'new',/,
  );
  // Only the person's own presses touch Darkbloom: Sign in to Darkbloom, and Flow C's Connect.
  assert.equal((tsx.match(/postSignIn\(/g) ?? []).length, 1);
  assert.doesNotMatch(tsx, /'\/api\/darkbloom-setup'/); // the consent POST lives in darkbloom-consent.tsx
  // The button and its count: "Open dashboard" counts as today's "Agree and open dashboard".
  assert.equal(existingButton, 'Open dashboard');
  assert.equal(
    mainButton(
      flowCountInputs('existing', {
        inApp: true,
        canEarn: true,
        primaryUpdate: false,
      }),
    ),
    'agree',
  );
});

test('flow A’s status line, in BK Onboarding’s words', () => {
  assert.equal(existingTitle, 'Darkbloom is on this Mac');
  assert.deepEqual(
    existingStatusLine({
      online: true,
      model: 'Gemma 4 26B',
      loginPresent: true,
      unverified: false,
    }),
    { text: 'Running Gemma 4 26B.', signIn: false },
  );
  assert.deepEqual(
    existingStatusLine({
      online: false,
      model: '',
      loginPresent: true,
      unverified: false,
    }),
    { text: 'Stopped. You can start it from the dashboard.', signIn: false },
  );
  assert.deepEqual(
    existingStatusLine({
      online: false,
      model: '',
      loginPresent: false,
      unverified: false,
    }),
    { text: 'Not signed in.', signIn: true },
  );
  assert.equal(signInLabel, 'Sign in to Darkbloom');
  // Unverified (today's leave-alone): watch only, whatever else is true.
  assert.deepEqual(
    existingStatusLine({
      online: true,
      model: 'x',
      loginPresent: false,
      unverified: true,
    }),
    { text: 'BloomGauge will only watch this Darkbloom.', signIn: false },
  );
  assert.equal(
    existingOptionsLine,
    'BloomGauge watches only. Turn on the Manager any time in Control, Now.',
  );
  assert.equal(changeLabel, 'Change');
});

test('the chooser and the viewer, in the spec’s words; the viewer is never a third path', () => {
  assert.equal(chooserTitle, 'Welcome to BloomGauge');
  assert.equal(chooserNew.title, 'Set up this Mac to earn');
  // The spec's line, plus what "5 minutes" is: your time. Earning waits on the model download
  // and Darkbloom's approval (first-week report, change 6; Andrew OK'd the six, Oct 16).
  assert.equal(
    chooserNew.detail,
    'Installs Darkbloom for you. New or existing account. About 5 minutes of your time, no Terminal. Earning starts once the model has downloaded.',
  );
  assert.equal(chooserViewer.title, 'Watch my other Macs');
  assert.equal(
    chooserViewer.detail,
    'This Mac won’t earn. See your other Mac’s earnings here.',
  );
  assert.equal(viewerTitle, 'Watch your earning Mac from here');
  assert.equal(
    viewerIneligible,
    'This Mac can’t earn with Darkbloom (it needs Apple Silicon and 48 GB+).',
  );
  assert.equal(
    viewerBody,
    'On the Mac that earns, open BloomGauge → More → Settings → Phone access and copy its address. Paste it here.',
  );
  assert.equal(viewerConnect, 'Connect');
  assert.equal(viewerSkip, 'Skip for now');
  const tsx = firstLaunch();
  // Two buttons on the chooser, no third.
  assert.equal((tsx.match(/className="setup-choice"/g) ?? []).length, 2);
  // Connect is My Macs' add, exactly; then setup finishes and the app shows that Mac's own
  // dashboard in this window as home (App.swift startWatching), never before setup is done.
  assert.match(tsx, /JSON\.stringify\(\{ action: 'add', name, url \}\)/);
  assert.match(tsx, /'X-Bloom-Action': 'machines'/);
  const connect = tsx.slice(
    tsx.indexOf('async function connect()'),
    tsx.indexOf('async function move()'),
  );
  // finish() closes the screen, so the watch (and its message) must come first.
  assert.ok(
    connect.indexOf("sendSetup('watch'") < connect.indexOf('await finish();'),
  );
  assert.match(
    connect,
    /if \(!data\?\.preview && app\) \{\s*const reply = await sendSetup\('watch', \{ url, name \}, 8000\);/,
  );
  // The viewer turns nothing on: Manager false in the POST, no Keep my model loaded, no Open
  // at Login or notification ask (the app's finish command is skipped).
  const finishC = tsx.slice(
    tsx.indexOf('async function finish()'),
    tsx.indexOf('async function signIn()'),
  );
  assert.match(finishC, /const viewer = flow === 'viewer';/);
  assert.match(finishC, /manager: viewer \? false : managerOn,/);
  assert.match(
    finishC,
    /keepLoaded: canEarn && !inApp && !viewer \? keepLoaded : null,/,
  );
  assert.match(
    finishC,
    /plan\.native && !viewer \? sendSetup\('finish', plan\.native, 4000\) : null,/,
  );
  // The pasted address is sent as an origin, and a Mac the app couldn't open here is said.
  assert.match(connect, /const url = normalizeOrigin\(macUrl\);/);
  // The watch comes before finish() (which closes the screen), and a Mac that couldn't open
  // here keeps setup open: Continue finishes without a second add.
  assert.match(connect, /sendSetup\('watch'[\s\S]*?return;\s*\}\s*\}\s*await finish\(\);/);
  assert.match(
    connect,
    /if \(!reply\?\.watching\) \{\s*setSaving\(false\);\s*setWatchFailed\(true\);\s*setError\(watchNotOpened\(name\)\);\s*return;/,
  );
  assert.match(source('../components/dashboard/first-launch.tsx'), /void \(watchFailed \? finish\(\) : connect\(\)\);/);
  const swift = source('../native/App.swift');
  assert.match(
    swift,
    /func bloomWatchHeader\(_ name:String\)->String\{"Watching \\\(name\)"\}/,
  );
  assert.match(swift, /let bloomWatchChangeTitle="Change"/);
  // The viewer's press counts as Continue, as the viewer path did.
  assert.equal(
    mainButton(
      flowCountInputs('viewer', {
        inApp: false,
        canEarn: true,
        primaryUpdate: false,
      }),
    ),
    'continue',
  );
});

test('flow B is today’s setup screen, unchanged, reached from the chooser', () => {
  // Andrew (Oct 5): "fewer words is for the app itself, not the onboarding flow."
  assert.equal(agreeAndSetUp, 'Agree and set up');
  for (const [inApp, expected] of [
    [true, 'agree-setup'],
    [false, 'agree'],
  ])
    assert.equal(
      mainButton(
        flowCountInputs('new', { inApp, canEarn: true, primaryUpdate: false }),
      ),
      expected,
    );
  assert.equal(
    mainButton(
      flowCountInputs('new', {
        inApp: false,
        canEarn: true,
        primaryUpdate: true,
      }),
    ),
    'continue',
  );
  const tsx = firstLaunch();
  const b = tsx.slice(
    tsx.indexOf("flow === 'new' ? ("),
    tsx.indexOf('<h1>{viewerTitle}</h1>'),
  );
  // Today's title, explanation, requirement rows, Darkbloom rows, consent block, option rows
  // with their descriptions, the consent paragraph and the footnote, all on the screen.
  assert.match(b, /<div className="eyebrow">SETUP<\/div>/);
  assert.match(b, /<h1>Get this Mac earning\.<\/h1>/);
  // Plus the one new link, next to today's explanation.
  assert.equal(earningsLink.href, 'https://bloomgauge.io/earnings');
  assert.match(b, /href=\{earningsLink\.href\}/);
  assert.match(
    b,
    /BloomGauge shows your Darkbloom earnings and keeps this Mac/,
  );
  assert.match(
    b,
    /<MacChecks checks=\{checks!\} inlineUpdate=\{!primaryUpdate\} \/>/,
  );
  assert.match(b, /title="Darkbloom"/);
  assert.match(b, /\{darkbloom\.showEarnings && \(/);
  assert.match(b, /\{inApp && consent && \(\s*<ConsentBlock/);
  assert.match(b, /\{keepFieldset\}/);
  assert.match(
    b,
    /<p className="setup-consent-line">\s*\{consentFor\(managerOn\)\} \{!data\.testBuild && usageDataLine\}/,
  );
  // The footnote's words follow the macOS 27 switch (lib/macos27.ts; off: today's).
  assert.match(
    b,
    /\{primaryUpdate\s*\?\s*updateFirstNoteFor\(NEW_SETUP_REQUIRES_27\)\s*:\s*laterNote\}/,
  );
  assert.match(b, /\{blocker && \(/);
  assert.doesNotMatch(b, /changeButton|agreementLine|setup-options-line/);
  // Its words are today's (lib/setup-defaults).
  assert.match(
    consentText,
    /^Earnings vary; forecasts are estimates, not guaranteed income\./,
  );
  assert.equal(
    usageDataLine,
    'BloomGauge also shares anonymous usage data and pseudonymous detailed usage data to improve the app and its estimates.',
  );
  // The Software Update path for macOS 26 is as today.
  assert.match(
    tsx,
    /<SoftwareUpdate tone="primary" onPress=\{\(\) => countPress\('update'\)\} \/>/,
  );
  // Getting ready is unchanged: this file doesn't touch it.
  assert.doesNotMatch(tsx, /getting-ready|GettingReady/);
});

test('one agreement line, the same in flows A and C', () => {
  assert.equal(agreement.lead, 'By continuing you agree to the');
  assert.equal(agreement.terms, 'terms');
  assert.equal(
    agreement.usage,
    'BloomGauge shares anonymous and pseudonymous usage data to improve the app and its estimates.',
  );
  assert.equal(agreement.privacy, 'Privacy notice');
  const tsx = firstLaunch();
  assert.equal((tsx.match(/\{agreementLine\}/g) ?? []).length, 2); // A and C
  // Flow A's consent wording (consentFor) is only under Change.
  const a = tsx.slice(
    tsx.indexOf("flow === 'existing' ? ("),
    tsx.indexOf("flow === 'new' ? ("),
  );
  assert.doesNotMatch(a, /consentFor\(/);
});

test('step 0: move to Applications, before any flow', () => {
  assert.equal(locationStep('applications', false), null);
  assert.equal(locationStep(undefined, false), null); // a browser, or an older app
  for (const location of ['disk-image', 'temporary'])
    assert.deepEqual(locationStep(location, false), {
      title: 'Move BloomGauge to Applications',
      body: 'It has to run from Applications to keep working and update itself.',
      button: 'Move and reopen',
      later: 'Not now',
    });
  assert.equal(
    locationStep('elsewhere', false).body,
    'Updates work best from Applications.',
  );
  // "Not now" keeps today's notice (Overview's AppLocationNotice is untouched).
  assert.equal(locationStep('disk-image', true), null);
  const tsx = firstLaunch();
  assert.match(tsx, /sendSetup\('move-to-applications', \{\}, 30000\)/);
  assert.match(tsx, /\) : step0 \? \(/);
  // Step 0 comes before the chooser and the flows in the screen order.
  assert.ok(tsx.indexOf('step0 ? (') < tsx.indexOf('flow === null ? ('));
  assert.match(
    source('../components/dashboard/update-notice.tsx'),
    /export function useAppLocation\(\)/,
  );
});

test('each new screen stays short: the visible words before Change or Why?', () => {
  const agreementWords = words(
    agreement.lead,
    agreement.terms,
    agreement.usage,
    agreement.privacy,
  );
  const a =
    words(
      existingTitle,
      'Stopped. You can start it from the dashboard.',
      existingOptionsLine,
      changeLabel,
      existingButton,
    ) + agreementWords;
  const chooser = words(
    chooserTitle,
    chooserNew.title,
    chooserNew.detail,
    chooserViewer.title,
    chooserViewer.detail,
  );
  const c =
    words(
      viewerTitle,
      viewerIneligible,
      whyLabel,
      viewerBody,
      'Address',
      'Name (optional)',
      viewerConnect,
      viewerHelp.lead,
      viewerHelp.label,
      viewerSkip,
    ) + agreementWords;
  const step0 = words(...Object.values(locationStep('disk-image', false)));
  // The spec's ceiling is ~60 for the new screens (B keeps today's text and is exempt);
  // C with the ineligible line carries the spec's own sentences plus the agreement line and
  // runs over it, so this pins what it fits under.
  assert.ok(a <= 60, `A: ${a}`);
  assert.ok(chooser <= 60, `chooser: ${chooser}`);
  assert.ok(step0 <= 60, `step 0: ${step0}`);
  assert.ok(c <= 80, `C: ${c}`);
  assert.equal(MIN_MEMORY_GB, 48); // the viewer line's "48 GB+" (setup-flow.ts's own copy)
});

test('no Terminal, no commands, BloomGauge by name', () => {
  const text = source('./setup-flow.ts');
  assert.doesNotMatch(text, /Bloomkeeper|\bdarkbloom [a-z]|\$ /);
  const tsx = firstLaunch();
  assert.doesNotMatch(tsx, /Bloomkeeper|one command to paste/);
});
