// View from any browser (b57-browser-view; in user builds since 1.62): the switch's native mirror,
// the row's words, reading GET /api/browser-view, and the shared cases that keep
// native/browser_view.py's copies of macState and the Pulse's word equal to the originals.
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
  BROWSER_VIEW,
  BROWSER_VIEW_ACTION,
  BROWSER_VIEW_PATH,
  PAGE_BASE,
  browserViewCopy,
  browserViewShown,
  browserViewStatus,
  readBrowserView,
} = await import('./browser-view.ts');
const { macState } = await import('./my-macs.ts');
const { pulseRuler, pulseZone, pulseZoneLabel } =
  await import('./pulse-ruler.ts');

const root = new URL('../', import.meta.url);
const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
const native = read('native/browser_view.py');
const cases = JSON.parse(read('native/browser_view_cases.json'));
const token = 'A'.repeat(20) + '_-' + 'b'.repeat(21);

test('the switch: on in user builds, and the native copy agrees', () => {
  assert.equal(BROWSER_VIEW, true);
  assert.match(native, /^BROWSER_VIEW = True$/m);
  assert.match(native, /^PERSONAL_ONLY = False$/m);
  // One definition each.
  assert.equal(
    read('lib/browser-view.ts').match(/export const BROWSER_VIEW = /g)?.length,
    1,
  );
  assert.equal(native.match(/^BROWSER_VIEW = /gm)?.length, 1);
  // The comments say it ships to users in 1.62 and how to go back.
  assert.match(read('lib/browser-view.ts'), /In user builds since 1\.62/);
  assert.match(native, /SHIPS TO USERS IN 1\.62/);
  // The same route, action and page host on both sides.
  assert.match(native, new RegExp(`^PATH = '${BROWSER_VIEW_PATH}'$`, 'm'));
  assert.match(native, new RegExp(`^ACTION = '${BROWSER_VIEW_ACTION}'$`, 'm'));
  assert.match(native, new RegExp(`^PAGE_BASE = '${PAGE_BASE}'$`, 'm'));
  assert.match(native, /^API_BASE = 'https:\/\/bloomformac\.com'$/m);
});

test('the row’s words: plain, short, the product rules', () => {
  assert.equal(browserViewCopy.title, 'View from any browser');
  assert.equal(
    browserViewCopy.note,
    'Anyone with this link can see this Mac’s earnings and status. No controls.',
  );
  const all = Object.values(browserViewCopy).join(' ');
  assert.doesNotMatch(all, /optimizer|usage data|terminal|darkbloom /i);
  assert.match(native, /'Turn this on or off in BloomGauge on your Mac\.'/);
  assert.equal(
    browserViewCopy.macOnly,
    'Turn this on or off in BloomGauge on your Mac.',
  );
});

test('reading the answer: the link only when it is the page’s own address', () => {
  const mac = {
    available: true,
    on: true,
    canManage: true,
    link: `https://bloomgauge.io/v/${token}`,
    lastSentAt: 1000,
    sending: 'ok',
  };
  assert.deepEqual(readBrowserView(mac), mac);
  assert.equal(
    readBrowserView({ ...mac, link: 'https://evil.example/v/' + token }).link,
    null,
  );
  assert.equal(
    readBrowserView({ ...mac, link: 'https://bloomgauge.io/v/short' }).link,
    null,
  );
  // Off: no link, time or state, whatever was sent.
  assert.deepEqual(readBrowserView({ ...mac, on: false }), {
    available: true,
    on: false,
    canManage: true,
    link: null,
    lastSentAt: null,
    sending: null,
  });
  // A build without it.
  const none = readBrowserView({ ...mac, available: false });
  assert.equal(none.on, false);
  assert.equal(browserViewShown(none), false);
  assert.equal(browserViewShown(readBrowserView(mac)), true);
  assert.equal(browserViewShown(null), false);
  for (const bad of [null, [], 'x', { on: true }, { ...mac, canManage: 'yes' }])
    assert.equal(readBrowserView(bad), null);
  assert.equal(readBrowserView({ ...mac, sending: 'odd' }).sending, null);
});

test('the update line', () => {
  const view = readBrowserView({
    available: true,
    on: true,
    canManage: true,
    link: null,
    lastSentAt: null,
    sending: 'waiting',
  });
  assert.equal(browserViewStatus(view, 100), 'Sending the first update…');
  assert.equal(
    browserViewStatus({ ...view, lastSentAt: 90 }, 100),
    'Updated just now',
  );
  assert.equal(
    browserViewStatus({ ...view, lastSentAt: 100 - 185 }, 100),
    'Updated 3 min ago',
  );
  assert.equal(
    browserViewStatus({ ...view, lastSentAt: 100 - 7300 }, 100),
    'Updated 2 h ago',
  );
  assert.equal(
    browserViewStatus({ ...view, sending: 'failed', lastSentAt: 50 }, 100),
    'Can’t reach the website. Trying again every 2 minutes.',
  );
  assert.equal(
    browserViewStatus({ ...view, sending: 'refused', lastSentAt: 50 }, 100),
    'The website refused the last update.',
  );
  assert.equal(
    readBrowserView({ ...view, sending: 'refused' }).sending,
    'refused',
  );
  assert.equal(browserViewStatus({ ...view, on: false }, 100), null);
});

test('the native copies match the originals on the shared cases', () => {
  assert.ok(cases.states.length >= 15 && cases.zones.length >= 15);
  for (const c of cases.states)
    assert.equal(macState(c.status, c.report), c.state, JSON.stringify(c));
  for (const c of cases.zones) {
    const zone = pulseZone(c.rate, pulseRuler(c.ruler));
    assert.equal(zone ? pulseZoneLabel[zone] : null, c.zone, JSON.stringify(c));
  }
});

test('model text the Mac sends passes the site’s own rule', () => {
  // BK Release's character class and limit for model and demand text.
  const site = /^[\p{L}\p{N} ·.,:()+\-/×_]+$/u;
  assert.ok(cases.models.length >= 6);
  for (const c of cases.models) {
    if (c.text == null) continue;
    assert.match(c.text, site, c.text);
    assert.ok(c.text.length <= 80, c.text);
    assert.doesNotMatch(c.text, /:\/\/|www\.|@|\.local|\.ts\.net|…/i, c.text);
  }
  for (const c of cases.chars)
    assert.equal(site.test(c.char), c.ok, JSON.stringify(c));
});

test('the Settings row is behind the switch, near phone access, with Mac-only controls', () => {
  const screen = read('components/dashboard/settings-screen.tsx');
  assert.match(screen, /BROWSER_VIEW && <BrowserViewSetting \/>/);
  assert.ok(
    screen.indexOf('<PhoneAccess />') <
      screen.indexOf('<BrowserViewSetting />'),
  );
  const row = read('components/dashboard/browser-view.tsx');
  assert.match(row, /browserViewShown\(view\)/);
  assert.match(row, /disabled=\{busy \|\| !v\.canManage\}/);
  assert.match(row, /'X-Bloom-Action': BROWSER_VIEW_ACTION/);
});
