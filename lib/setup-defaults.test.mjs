import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  consentFor,
  consentText,
  finishPlan,
  keepEarningCopy,
  keepLoadedOffer,
  laterNote,
  managerOnDefault,
  SETUP_PRIVACY_URL,
  setupButtonLabel,
} from './setup-defaults.ts';

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const firstLaunch = () => source('../components/dashboard/first-launch.tsx');

test('one setup screen: no step list, no second or third screen', () => {
  const tsx = firstLaunch();
  for (const gone of [
    'Make it yours',
    'Ready to observe',
    'setup-steps',
    'setStep',
  ])
    assert.ok(!tsx.includes(gone), gone);
  assert.match(tsx, /Get this Mac earning\./);
  // Plain words: no "one screen" note to self in the eyebrow.
  assert.match(tsx, /<div className="eyebrow">SETUP<\/div>/);
  assert.ok(!tsx.includes('ONE SCREEN'));
});

test('the legal checkbox, electricity price and usage button are out of setup', () => {
  const tsx = firstLaunch();
  for (const gone of [
    'understood,',
    'setUnderstood',
    'setup-consent"',
    'Electricity price',
    '/api/energy/tariff',
    'UsageSharing',
    'Open Darkbloom setup',
  ])
    assert.ok(!tsx.includes(gone), gone);
  // Still reachable later.
  assert.match(
    laterNote,
    /Electricity price, usage sharing and phone access are in More/,
  );
});

test('the consent is the main button, with the privacy notice on bloomgauge.io', () => {
  assert.equal(setupButtonLabel, 'Agree and open dashboard');
  // Andrew (Sep 30): the Manager is on for new installs; the agreed wording.
  assert.equal(
    consentText,
    'Earnings vary; forecasts are estimates, not guaranteed income. BloomGauge’s Manager runs the model expected to pay most on your Mac, switches when another clearly pays more and, at most once a day, tries an untried model for an hour; you can turn the Manager off any time.',
  );
  assert.equal(
    managerOnDefault,
    'BloomGauge’s Manager runs the model expected to pay most on your Mac, switches when another clearly pays more and, at most once a day, tries an untried model for an hour; you can turn the Manager off any time.',
  );
  // Unticked, the line says what will actually happen.
  assert.match(
    consentFor(false),
    /won’t switch models until you turn the Manager on/,
  );
  assert.doesNotMatch(consentText, /starts without switching models/);
  assert.equal(SETUP_PRIVACY_URL, 'https://bloomgauge.io/privacy');
  const tsx = firstLaunch();
  assert.ok(!tsx.includes('bloomformac.com'));
  assert.match(tsx, /href=\{SETUP_PRIVACY_URL\}/);
  // The one press sends the agreement the collector requires.
  assert.match(
    tsx,
    /action: 'complete',\s*understood: true,\s*manager: viewer \? false : managerOn,/,
  );
  // The app lets this exact link open in the browser (native/test_help_link.py checks it).
  const swift = source('../native/App.swift');
  assert.match(
    swift,
    /guard url\.host == "bloomgauge\.io" \|\| url\.host == "bloomformac\.com" else\{return false\}/,
  );
  assert.match(
    swift,
    /\["","\/","\/support","\/privacy","\/changelog","\/beta\/quickstart","\/guide","\/earnings"\]\.contains\(url\.path\) && url\.fragment == nil/,
  );
});

test('“Choose Optimizer on” is gone; the manager is named plainly', () => {
  const tsx = firstLaunch();
  assert.ok(!tsx.includes('Choose Optimizer on'));
  // The old "doesn't switch models on its own" note is gone: Manager on is a ticked line.
  assert.ok(!tsx.includes('switch models on its own'));
  assert.equal(
    keepEarningCopy.manager.title,
    'Let the Manager run the recommended model (Manager on)',
  );
  // A new install's Manager runs Recommended (removing the home model, Oct 29): it says when
  // it switches, never that it "may switch" (first-week report, change 6).
  assert.equal(
    keepEarningCopy.manager.detail,
    'It runs the model expected to pay most here, switches only when another clearly pays more, and recovers by itself. At most once a day it may try a model with no real pay yet for an hour. Turn the Manager off any time.',
  );
  assert.doesNotMatch(keepEarningCopy.manager.detail, /may switch/);
  for (const text of [
    laterNote,
    consentFor(false),
    consentText,
    keepEarningCopy.notifications,
    ...Object.values(keepEarningCopy.openAtLogin),
    ...Object.values(keepEarningCopy.keepLoaded),
  ])
    assert.doesNotMatch(
      text,
      /alarm|daemon|SMAppService|guardian|Optimizer on/i,
    );
});

test('keep-earning settings start ticked for a new provider, unticked for an existing one', () => {
  const tsx = firstLaunch();
  assert.match(tsx, /\[openAtLogin, setOpenAtLogin\] = useState\(true\)/);
  // null: the flow's default until changed (lib/setup-flow.ts).
  assert.match(
    tsx,
    /\[managerTicked, setManagerTicked\] = useState<boolean \| null>\(null\)/,
  );
  assert.match(
    tsx,
    /\[keepLoadedTicked, setKeepLoadedTicked\] = useState<boolean \| null>\(null\)/,
  );
  assert.match(
    tsx,
    /const defaultTicked = existing \? EXISTING_PROVIDER_KEEP_EARNING_TICKED : true;/,
  );
  // Only on a Mac that can run Darkbloom; unticked sends manager: false.
  assert.match(tsx, /const managerOn = canEarn && managerWanted;/);
});

test('the main button turns on what stayed ticked, and nothing already on', () => {
  const on = { available: true, on: false };
  assert.deepEqual(
    finishPlan({
      app: true,
      loginState: 'off',
      openAtLogin: true,
      keepLoaded: on,
      keepLoadedTicked: true,
    }),
    { native: { openAtLogin: true, notifications: true }, keepLoaded: true },
  );
  // Unticked: left alone.
  assert.deepEqual(
    finishPlan({
      app: true,
      loginState: 'off',
      openAtLogin: false,
      keepLoaded: on,
      keepLoadedTicked: false,
    }),
    { native: { openAtLogin: false, notifications: true }, keepLoaded: false },
  );
  // Already on: nothing to send for it.
  assert.deepEqual(
    finishPlan({
      app: true,
      loginState: 'on',
      openAtLogin: true,
      keepLoaded: { available: true, on: true },
      keepLoadedTicked: true,
    }),
    { native: { openAtLogin: false, notifications: true }, keepLoaded: false },
  );
  // A build without Keep my model loaded, or a browser without the app bridge.
  assert.deepEqual(
    finishPlan({
      app: false,
      loginState: null,
      openAtLogin: true,
      keepLoaded: null,
      keepLoadedTicked: true,
    }),
    { native: null, keepLoaded: false },
  );
  // The setup preview changes nothing on this Mac.
  assert.equal(
    finishPlan({
      app: true,
      loginState: 'preview',
      openAtLogin: true,
      keepLoaded: null,
      keepLoadedTicked: true,
    }).native,
    null,
  );
});

test('Keep my model loaded uses guardian_idle’s own on-path', () => {
  const tsx = firstLaunch();
  assert.match(
    tsx,
    /action: 'keep-loaded',\s*requestId: crypto\.randomUUID\(\),\s*enabled: true/,
  );
  assert.match(tsx, /'X-Bloom-Action': 'optimizer'/);
});

test('Keep my model loaded is offered only when this build has it', () => {
  assert.equal(keepLoadedOffer({}), null); // public build: no keepLoaded part
  assert.equal(keepLoadedOffer(null), null);
  assert.equal(
    keepLoadedOffer({ keepLoaded: { enabled: false, state: 'unsupported' } }),
    null,
  );
  assert.equal(
    keepLoadedOffer({ keepLoaded: { enabled: 'no', state: 'off' } }),
    null,
  );
  assert.deepEqual(
    keepLoadedOffer({ keepLoaded: { enabled: false, state: 'checking' } }),
    { available: true, on: false },
  );
  assert.deepEqual(
    keepLoadedOffer({ keepLoaded: { enabled: true, state: 'on' } }),
    { available: true, on: true },
  );
  // Shared setup code never imports the private Guardian modules (public sync drops them).
  assert.doesNotMatch(firstLaunch(), /guardian-/);
});

test('below macOS 27 without Darkbloom, Software Update is the main button', async () => {
  const { updateFirst, setUpAnyway, setUpAnywayNote, updateFirstNote } =
    await import('./setup-defaults.ts');
  assert.equal(updateFirst('recommended', false), true); // macOS 26, no Darkbloom
  assert.equal(updateFirst('recommended', true), false); // 26, already running: no nagging
  assert.equal(updateFirst('required', true), true); // below 26
  assert.equal(updateFirst(null, false), false); // macOS 27
  // The quiet way on names this Mac's macOS (BK Onboarding, Oct 7); its press shows one line
  // and then the agree button.
  assert.equal(setUpAnyway(26), 'Set up on macOS 26 anyway');
  assert.equal(setUpAnyway(15), 'Set up on macOS 15 anyway');
  for (const unknown of [null, undefined, 0, 26.5, NaN])
    assert.equal(setUpAnyway(unknown), 'Set up on this macOS anyway');
  assert.equal(
    setUpAnywayNote,
    'Gets paid requests for now, but no base reward below macOS 27. Darkbloom may later stop sending it work.',
  );
  assert.match(updateFirstNote, /device-management profile/);
  const tsx = firstLaunch();
  // Its press also sends the queued setup counts (setup-counts.ts, option b).
  assert.match(
    tsx,
    /primaryUpdate \? \([\s\S]{0,120}<SoftwareUpdate\s+tone="primary"\s+onPress=\{\(\) => countPress\('update'\)\}\s*\/>/,
  );
  assert.match(tsx, /className="text-link setup-continue"/);
  assert.match(tsx, /setUpAnyway\(macOSMajor\(data\?\.macOS\)\)/);
  // First press: the line and the agree button; only the agree button finishes setup.
  assert.match(
    tsx,
    /\{anyway \? \(\s*<>\s*<p className="setup-anyway-note"[^>]*>\s*\{setUpAnywayNote\}\s*<\/p>\s*<button[\s\S]{0,160}onClick=\{\(\) => void finish\(\)\}\s*>\s*\{saving \? 'Saving…' : anywayConfirm\}/,
  );
  assert.match(tsx, /onClick=\{\(\) => setAnyway\(true\)\}\s*>\s*\{agreeLabel\}/);
  assert.match(tsx, /const anywayConfirm = existing \? existingButton : setupButtonLabel;/);
  assert.match(
    tsx,
    /<MacChecks checks=\{checks!\} inlineUpdate=\{!primaryUpdate\} \/>/,
  );
});

test('before sign-in, Darkbloom is one row, not two pending dots', async () => {
  const { darkbloomCheck } = await import('./setup-defaults.ts');
  const none = darkbloomCheck({
    installed: false,
    online: false,
    loginPresent: false,
    earningsConnected: false,
  });
  assert.deepEqual([none.good, none.showEarnings], [false, false]);
  assert.equal(
    none.detail,
    'Not installed yet. If BloomGauge can’t set it up here, install Darkbloom from darkbloom.dev, then reopen BloomGauge.',
  );
  assert.doesNotMatch(none.detail, /command|paste|Terminal/);
  // "darkbloom.dev" is a link inside the sentence, opened outside the app like the others.
  assert.deepEqual(none.link, {
    href: 'https://darkbloom.dev',
    label: 'darkbloom.dev',
    inline: true,
  });
  assert.ok(none.detail.includes(none.link.label));
  // Not on the in-app or update-first lines.
  for (const over of [{ inApp: true }, { afterUpdate: true }])
    assert.equal(
      darkbloomCheck({ installed: false, online: false, loginPresent: false, earningsConnected: false, ...over }).link,
      undefined,
    );
  const tsx = firstLaunch();
  assert.match(tsx, /link=\{waitingForConsent \? undefined : darkbloom\.link\}/);
  assert.match(
    tsx,
    /\{detail\.slice\(0, at\)\}\s*\{anchor\}\s*\{detail\.slice\(at \+ link!\.label\.length\)\}/,
  );
  assert.match(tsx, /<a\s+className="text-link"\s+href=\{link\.href\}\s+target="_blank"\s+rel="noreferrer"\s*>/);
  const installed = darkbloomCheck({
    installed: true,
    online: false,
    loginPresent: false,
    earningsConnected: false,
  });
  assert.equal(
    installed.detail,
    'Installed, not signed in yet. Press Sign in to Darkbloom on the dashboard.',
  );
  // The dashboard's own button label (lib/darkbloom-signin SIGNIN_LABEL).
  const { SIGNIN_LABEL } = await import('./darkbloom-signin.ts');
  assert.ok(installed.detail.includes(SIGNIN_LABEL));
  assert.equal(installed.good, false);
  const running = darkbloomCheck({
    installed: true,
    online: true,
    loginPresent: true,
    earningsConnected: true,
  });
  assert.deepEqual([running.good, running.showEarnings], [true, true]);
  assert.match(running.detail, /Installed and running/);
  assert.match(firstLaunch(), /\{darkbloom\.showEarnings && \(/);
});

test('with in-app setup, the Darkbloom row says BloomGauge sets it up', async () => {
  const { darkbloomCheck } = await import('./setup-defaults.ts');
  const none = darkbloomCheck({
    installed: false,
    online: false,
    loginPresent: false,
    earningsConnected: false,
    inApp: true,
  });
  assert.equal(
    none.detail,
    'Not installed yet. BloomGauge sets it up for you, as listed below.',
  );
  assert.doesNotMatch(none.detail, /Terminal|paste/);
});

test('"Agree and set up": the consent goes first, the rest never agrees twice', () => {
  const tsx = firstLaunch();
  // Only on a Mac that passes every check, macOS 27 or later.
  assert.match(
    tsx,
    /offerSetup =\s*setupOpen && !!checks && checks\.canEarn && checks\.softwareUpdate === null/,
  );
  const finish = tsx.slice(tsx.indexOf('async function finish()'));
  assert.ok(
    finish.indexOf('agreeToSetup(') < finish.indexOf("fetch('/api/setup'"),
    'the Darkbloom consent is sent before setup completes',
  );
  assert.match(finish, /!agreed\.current/);
  // Keep my model loaded is the backend's job then (before Darkbloom's first start).
  assert.match(
    finish,
    /keepLoaded: canEarn && !inApp && !viewer \? keepLoaded : null/,
  );
  // Open at Login and the notification prompt: the app's existing `finish` command.
  assert.match(finish, /sendSetup\('finish', plan\.native, 4000\)/);
});

test('a Mac Darkbloom won’t accept gets viewer wording, not a command to paste', async () => {
  const { darkbloomCheck, viewerOnly } = await import('./setup-defaults.ts');
  const small = darkbloomCheck({
    installed: false,
    online: false,
    loginPresent: false,
    earningsConnected: false,
    canEarn: false,
  });
  assert.equal(
    small.detail,
    'This Mac can’t earn with Darkbloom yet. BloomGauge still shows earnings from your other Macs.',
  );
  assert.equal(small.detail, viewerOnly);
  assert.doesNotMatch(small.detail, /paste|command/);
  assert.match(firstLaunch(), /inApp,\s*canEarn,[\s\S]{0,160}?afterUpdate: primaryUpdate,\s*\}\);/);
});
