// "Set up on your phone" (1.62): what counts as set up, when the setup step and the Overview
// button show, the saved "hide", the wording the mock fixed, and where the pieces are wired.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

// The bundler's resolution: extensionless .ts imports between lib files.
const libRoot = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(libRoot.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const {
  PHONE_SETTINGS_TARGET,
  PHONE_SETUP_KEY,
  freshPhoneSetupState,
  phoneButtonKind,
  phoneButtonWanted,
  phoneNothingLeft,
  phoneIsSetUp,
  phoneSetupText,
  phoneStepWanted,
  readPhoneFacts,
  readPhoneSetupState,
  writePhoneSetupState,
} = await import('./phone-setup.ts');
const { browserViewCopy } = await import('./browser-view.ts');

const root = new URL('../', import.meta.url);
const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');

const browserAnswer = { available: true, on: false, canManage: true };
const remoteAnswer = { status: 'missing', canManage: true };
const none = readPhoneFacts(browserAnswer, remoteAnswer);

test('the facts: both answers, one answer, none', () => {
  assert.deepEqual(none, {
    browserAvailable: true,
    browserOn: false,
    tailscaleOn: false,
    canManage: true,
  });
  assert.equal(readPhoneFacts(null, null), null);
  assert.equal(readPhoneFacts({ available: 'yes' }, 7), null);
  // Only the Tailscale answer (the link's route is not there): still usable.
  assert.deepEqual(readPhoneFacts(null, remoteAnswer), {
    browserAvailable: false,
    browserOn: false,
    tailscaleOn: false,
    canManage: true,
  });
  // A build without the link answers available: false: it is never "on", and cannot manage.
  const without = readPhoneFacts(
    { available: false, on: true, canManage: true },
    { status: 'missing', canManage: false },
  );
  assert.equal(without.browserOn, false);
  assert.equal(without.canManage, false);
});

test('set up means the link or Tailscale is on', () => {
  assert.equal(phoneIsSetUp(null), false);
  assert.equal(phoneIsSetUp(none), false);
  assert.equal(phoneIsSetUp({ ...none, browserOn: true }), true);
  assert.equal(
    phoneIsSetUp(
      readPhoneFacts(browserAnswer, { status: 'enabled', canManage: true }),
    ),
    true,
  );
});

test('the setup step: once, for a Mac that can set up and has not, always in a preview', () => {
  assert.equal(phoneStepWanted(none, false), true);
  assert.equal(phoneStepWanted(null, false), false); // no answer from the Mac: no step
  assert.equal(phoneStepWanted({ ...none, browserOn: true }, false), false);
  assert.equal(phoneStepWanted({ ...none, tailscaleOn: true }, false), false);
  assert.equal(phoneStepWanted({ ...none, canManage: false }, false), false); // the phone
  assert.equal(phoneStepWanted(null, true), true); // a setup preview reads nothing
});

test('the Overview button: until a way is on or it is hidden, in the Mac window only', () => {
  const fresh = freshPhoneSetupState();
  assert.equal(phoneButtonWanted(none, fresh), true);
  assert.equal(phoneButtonWanted(null, fresh), false); // nothing known yet: no flash
  assert.equal(phoneButtonWanted(none, { hidden: true }), false);
  assert.equal(phoneButtonWanted({ ...none, browserOn: true }, fresh), false);
  // Tailscale on, link not: a separate "Get a private link" button (Andrew, Oct 18).
  const ts = { ...none, tailscaleOn: true, browserAvailable: true };
  assert.equal(phoneButtonKind(none, fresh), 'phone');
  assert.equal(phoneButtonKind(ts, fresh), 'link');
  assert.equal(phoneButtonKind(ts, { hidden: true }), null);
  assert.equal(phoneButtonKind({ ...ts, browserOn: true }, fresh), null);
  assert.equal(
    phoneButtonKind({ ...ts, browserAvailable: false }, fresh),
    null,
  );
  assert.equal(phoneButtonKind({ ...ts, canManage: false }, fresh), null);
  assert.equal(phoneNothingLeft(none), false);
  assert.equal(phoneNothingLeft(ts), false);
  assert.equal(phoneNothingLeft({ ...ts, browserOn: true }), true);
  assert.equal(phoneNothingLeft({ ...ts, browserAvailable: false }), true);
  assert.equal(phoneButtonWanted({ ...none, canManage: false }, fresh), false);
});

test('the saved choice survives damage and only ever means "hidden"', () => {
  assert.deepEqual(readPhoneSetupState(null), { hidden: false });
  assert.deepEqual(readPhoneSetupState('not json'), { hidden: false });
  assert.deepEqual(readPhoneSetupState('{"hidden":"yes"}'), { hidden: false });
  assert.deepEqual(readPhoneSetupState('{"hidden":true,"x":1}'), {
    hidden: true,
  });
  assert.deepEqual(
    readPhoneSetupState(writePhoneSetupState({ hidden: true })),
    { hidden: true },
  );
  assert.equal(PHONE_SETUP_KEY, 'bloom-phone-setup-v2');
});

test('the words Andrew approved in the mock', () => {
  const t = phoneSetupText;
  assert.equal(t.button, 'Set up on your phone');
  assert.equal(t.title, 'Check your Mac from your phone.');
  assert.equal(t.setUpLink, 'Set up the private link');
  assert.equal(t.tailscaleInstead, 'Use Tailscale instead');
  assert.equal(t.skip, 'Skip for now');
  // The privacy line says who can see what, that there are no controls, and where to turn it off.
  assert.equal(
    t.linkWarn,
    'Anyone with this link can see this Mac’s earnings and status. No controls. Turn it off any time in More › Settings.',
  );
  assert.ok(t.linkWarn.startsWith(browserViewCopy.note));
  for (const value of Object.values(t)) assert.doesNotMatch(value, /—/);
  assert.equal(PHONE_SETTINGS_TARGET, 'settings#phone');
});

test('wired: last setup step, the header button, the Overview card, the harness', () => {
  const launch = read('components/dashboard/first-launch.tsx');
  // After BloomGauge's own setup (finish), never for a Mac that only watches another.
  assert.match(
    launch,
    /setPhoneAfter\(!viewer && phoneStepWanted\(phoneFacts, !!data\?\.preview\)\)/,
  );
  assert.match(launch, /if \(data\?\.completed && !phoneAfter\) return/);
  assert.ok(
    launch.indexOf('<PhoneSetupStep') <
      launch.indexOf('Getting BloomGauge ready.'),
  );
  // The button sits in the header beside the status bubble, on every screen.
  assert.match(read('app/page.tsx'), /<PhoneSetupButton \/>\s*<BloomStatus/);
  assert.doesNotMatch(
    read('components/dashboard/earnings-pulse.tsx'),
    /PhoneSetupButton/,
  );
  // The button is the one phone suggestion: the 2-hour card, whose phone row it replaced and
  // whose Manager row repeated Earn more, left My Macs in the 1.62 polish.
  assert.doesNotMatch(read('app/page.tsx'), /<FeatureDiscovery/);
  // A new first-launch screen must be walked by the release check (the 1.61.2 tour lesson).
  const harness = read('native/release-browser.mjs');
  assert.match(harness, /Check your Mac from your phone\./);
  assert.match(harness, /setup phone step skippable/);
});

test('the sheet and the step turn the link on only from the Mac window, never in a preview', () => {
  const ui = read('components/dashboard/phone-setup.tsx');
  assert.match(ui, /preview \? EXAMPLE_LINK : await turnOnBrowserView\(\)/);
  const store = read('lib/phone-setup-store.ts');
  assert.match(store, /'X-Bloom-Action': BROWSER_VIEW_ACTION/);
  assert.match(store, /action: 'set', on: true/);
  // Reading the Mac stops for good once a way is on (the idle-polling rule).
  assert.match(ui, /usePhoneFacts\(visible && !madeHere, 300_000, true\)/);
});
