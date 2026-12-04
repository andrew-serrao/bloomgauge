// Add another Mac, phase A: the one-time card's rules, the static link, and the sheet's Copy
// link, Share… and QR code (rendered with React on the server). No network, no app.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

const root = new URL('../', import.meta.url);
const project = fileURLToPath(root);
// The bundler's resolution: '@/…' from the project root, extensionless .ts/.tsx.
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    const local =
      specifier.startsWith('@/') ||
      ((specifier.startsWith('./') || specifier.startsWith('../')) &&
        parent.startsWith(root.href) &&
        !parent.includes('/node_modules/'));
    if (local) {
      const base = specifier.startsWith('@/')
        ? fileURLToPath(new URL(specifier.slice(2), root))
        : fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts', base + '.tsx'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    if (
      url.startsWith(root.href) &&
      !url.includes('/node_modules/') &&
      /\.tsx?$/.test(url)
    ) {
      const file = fileURLToPath(url);
      const source = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
        fileName: file,
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          jsx: ts.JsxEmit.ReactJSX,
          verbatimModuleSyntax: false,
        },
      }).outputText;
      return { format: 'module', source, shortCircuit: true };
    }
    return next(url, context);
  },
});

const {
  ADD_MAC_EARNING_DAYS,
  addAnotherMacLink,
  addAnotherMacQr,
  addAnotherMacText: text,
  copyAddAnotherMacLink,
  readLocalAddMacChoice,
  shareAddAnotherMacLink,
  shareBridge,
  shareCommand,
  shareWay,
  shouldShowAddMacCard,
  validAddMacCardStatus,
  writeLocalAddMacChoice,
} = await import(pathToFileURL(project + 'lib/add-another-mac.ts').href);
const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { AddAnotherMacPanel } = await import(
  pathToFileURL(project + 'components/dashboard/add-another-mac.tsx').href
);

const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
const status = (overrides = {}) => ({
  schema: 1,
  available: true,
  setupComplete: true,
  earningDays: ADD_MAC_EARNING_DAYS,
  waiting: false,
  closed: false,
  ...overrides,
});
const ready = (overrides = {}) => ({
  status: status(),
  closedHere: false,
  earning: true,
  otherCards: 0,
  problemPrompt: false,
  ...overrides,
});
const panel = (props) =>
  renderToStaticMarkup(React.createElement(AddAnotherMacPanel, props));
const rect = { left: 120.4, top: 340.6, width: 96, height: 44 };

test('the link is exactly the static download link', () => {
  assert.equal(addAnotherMacLink, 'https://bloomgauge.io/#release');
  const url = new URL(addAnotherMacLink);
  assert.equal(url.origin, 'https://bloomgauge.io');
  assert.equal(url.pathname, '/');
  assert.equal(url.search, ''); // no ?from=app, no IDs
  assert.equal(url.hash, '#release');
  assert.equal(addAnotherMacQr, '/api/add-another-mac/qr.png');
  // The Mac's copies (the QR code, the share sheet) say the same.
  assert.match(
    read('native/add_another_mac.py'),
    /^LINK = 'https:\/\/bloomgauge\.io\/#release'$/m,
  );
  assert.match(
    read('native/App.swift'),
    /^let bloomAddAnotherMacLink="https:\/\/bloomgauge\.io\/#release"$/m,
  );
  // No other web address in the feature's page code.
  for (const file of [
    'lib/add-another-mac.ts',
    'components/dashboard/add-another-mac.tsx',
  ])
    assert.deepEqual(
      read(file).match(/https?:\/\/[^\s'"`)]+/g) ?? [],
      file.startsWith('lib/') ? [addAnotherMacLink] : [],
      file,
    );
});

test('the copy, word for word', () => {
  assert.deepEqual(
    {
      button: text.button,
      cardTitle: text.cardTitle,
      cardBody: text.cardBody,
      notNow: text.notNow,
      sheetTitle: text.sheetTitle,
      sheetBody: text.sheetBody,
      requirements: text.requirements,
      copy: text.copy,
      copied: text.copied,
      share: text.share,
      qrCaption: text.qrCaption,
      rowAction: text.rowAction,
    },
    {
      button: 'Add another Mac',
      cardTitle: 'Have another Mac?',
      cardBody: 'BloomGauge can set up Darkbloom on it too.',
      notNow: 'Not now',
      sheetTitle: 'Add another Mac',
      sheetBody:
        'On your other Mac, open this link and download BloomGauge. It checks the Mac and sets up Darkbloom for you, no Terminal needed.',
      requirements:
        'Needs an Apple Silicon Mac with 48 GB+ memory. Update to macOS 27 first.',
      copy: 'Copy link',
      copied: 'Copied',
      share: 'Share…',
      qrCaption: 'Scan with your iPhone, then open it on the Mac.',
      // 1.62 polish: All Macs' row; the Tailscale steps fold under Connect a Mac below it.
      rowAction: 'Send link',
    },
  );
});

test('the card waits for 3 earning days', () => {
  assert.equal(ADD_MAC_EARNING_DAYS, 3);
  assert.equal(shouldShowAddMacCard(ready()), true);
  for (const earningDays of [0, 1, 2])
    assert.equal(
      shouldShowAddMacCard(ready({ status: status({ earningDays }) })),
      false,
      `${earningDays} days`,
    );
  assert.equal(
    shouldShowAddMacCard(ready({ status: status({ setupComplete: false }) })),
    false,
  );
});

test('never on a day another one-time card has', () => {
  // The Mac says a card ahead of it in line has today (native/one_time_cards.py: the GitHub
  // star card is still open, or was closed today).
  assert.equal(
    shouldShowAddMacCard(ready({ status: status({ waiting: true }) })),
    false,
  );
  // Whatever else holds, a waiting card stays away.
  for (const earningDays of [0, 3])
    assert.equal(
      shouldShowAddMacCard(
        ready({ status: status({ waiting: true, earningDays }) }),
      ),
      false,
    );
  // The star card's rules too: problem and setup cards, the problem prompt, not earning.
  assert.equal(shouldShowAddMacCard(ready({ otherCards: 1 })), false);
  assert.equal(shouldShowAddMacCard(ready({ problemPrompt: true })), false);
  assert.equal(shouldShowAddMacCard(ready({ earning: false })), false);
  assert.equal(shouldShowAddMacCard(ready({ status: null })), false);
  // And one one-time card on screen at a time (lib/overview-cards).
  const card = read('components/dashboard/add-another-mac.tsx');
  assert.match(
    card,
    /const turn = useOneTimeTurn\('add-another-mac', wanted\);/,
  );
  assert.match(card, /\{turn && \(\s*<section className="add-mac-card"/);
});

test('"Add another Mac" or "Not now" means never again, on any device', () => {
  assert.equal(
    shouldShowAddMacCard(ready({ status: status({ closed: true }) })),
    false,
  );
  assert.equal(shouldShowAddMacCard(ready({ closedHere: true })), false);
  for (const action of ['add', 'dismiss'])
    for (const saved of [true, false])
      assert.deepEqual(
        readLocalAddMacChoice(writeLocalAddMacChoice({ action, saved })),
        { action, saved },
      );
  for (const raw of [
    null,
    '',
    '{',
    '[]',
    '"add"',
    '{"action":"star","saved":true}',
    '{"action":"add"}',
    '{"action":"add","saved":"yes"}',
  ])
    assert.equal(readLocalAddMacChoice(raw), null, String(raw));
  // The card saves the choice on the Mac with its own action header; the sheet opens on "add".
  const card = read('components/dashboard/add-another-mac.tsx');
  assert.match(card, /fetch\('\/api\/add-another-mac', \{\s*method: 'POST'/);
  assert.match(card, /'X-Bloom-Action': 'add-another-mac'/);
  assert.match(card, /if \(action === 'add'\) setSheet\(true\);/);
  assert.match(
    card,
    /onClick=\{\(\) => close\('add'\)\}[\s\S]*?\{text\.button\}/,
  );
  assert.match(
    card,
    /onClick=\{\(\) => close\('dismiss'\)\}[\s\S]*?\{text\.notNow\}/,
  );
});

test('only a well-formed reply from the Mac counts', () => {
  assert.equal(validAddMacCardStatus(status()), true);
  assert.equal(validAddMacCardStatus(status({ waiting: true })), true);
  for (const bad of [
    null,
    [],
    'yes',
    status({ schema: 2 }),
    status({ available: 'true' }),
    status({ waiting: undefined }),
    status({ waiting: 1 }),
    status({ closed: null }),
    status({ earningDays: -1 }),
    status({ earningDays: 4 }),
    status({ earningDays: 2.5 }),
  ])
    assert.equal(validAddMacCardStatus(bad), false, JSON.stringify(bad));
});

test('Copy link puts exactly the link on the clipboard', async () => {
  const copied = [];
  const scope = {
    navigator: { clipboard: { writeText: async (t) => void copied.push(t) } },
  };
  assert.equal(await copyAddAnotherMacLink(scope), true);
  assert.deepEqual(copied, ['https://bloomgauge.io/#release']);
  const refused = {
    navigator: {
      clipboard: {
        writeText: async () => {
          throw new Error('NotAllowedError');
        },
      },
    },
  };
  assert.equal(await copyAddAnotherMacLink(refused), false);
  assert.equal(await copyAddAnotherMacLink({ navigator: {} }), false);
  assert.equal(await copyAddAnotherMacLink({}), false);
});

test('Share… on the Mac: the macOS share sheet beside the button, told only where', async () => {
  const sent = [];
  const mac = {
    webkit: {
      messageHandlers: { bloomShare: { postMessage: (m) => sent.push(m) } },
    },
    navigator: { share: async () => assert.fail('the browser share sheet') },
  };
  assert.equal(shareWay(mac), 'mac');
  assert.ok(shareBridge(mac));
  assert.equal(await shareAddAnotherMacLink(rect, mac), true);
  assert.deepEqual(sent, [
    { action: 'add-another-mac', x: 120, y: 341, width: 96, height: 44 },
  ]);
  // The app shares its own copy of the link: the page never sends one.
  assert.doesNotMatch(JSON.stringify(sent), /http|bloomgauge/);
  // App.swift accepts exactly these keys and numbers in its range.
  assert.deepEqual(
    shareCommand({ left: Number.NaN, top: -2e6, width: -5, height: 3e6 }),
    { action: 'add-another-mac', x: 0, y: -100000, width: 0, height: 100000 },
  );
  const broken = {
    webkit: {
      messageHandlers: {
        bloomShare: {
          postMessage: () => {
            throw new Error('gone');
          },
        },
      },
    },
  };
  assert.equal(await shareAddAnotherMacLink(rect, broken), false);
});

test('Share… on the phone: its own share sheet, with only the link', async () => {
  const shared = [];
  const phone = {
    navigator: { share: async (data) => void shared.push(data) },
  };
  assert.equal(shareWay(phone), 'browser');
  assert.equal(shareBridge(phone), null);
  assert.equal(await shareAddAnotherMacLink(rect, phone), true);
  assert.deepEqual(shared, [{ url: 'https://bloomgauge.io/#release' }]);
  const cancelled = {
    navigator: {
      share: async () => {
        throw Object.assign(new Error('cancelled'), { name: 'AbortError' });
      },
    },
  };
  assert.equal(await shareAddAnotherMacLink(rect, cancelled), true);
  const refused = {
    navigator: {
      share: async () => {
        throw Object.assign(new Error('no'), { name: 'NotAllowedError' });
      },
    },
  };
  assert.equal(await shareAddAnotherMacLink(rect, refused), false);
  // Nowhere to share: no button.
  assert.equal(shareWay({ navigator: {} }), null);
  assert.equal(await shareAddAnotherMacLink(rect, { navigator: {} }), false);
});

test('the sheet: link, Copy link, Share… and the QR code are wired', () => {
  const mac = panel({ share: 'mac', qr: true });
  assert.ok(mac.includes(`<p>${text.sheetBody}</p>`));
  assert.ok(
    mac.includes(`<p class="add-mac-requirements">${text.requirements}</p>`),
  );
  assert.match(
    mac,
    /<input id="add-mac-link" readOnly="" spellCheck="false" value="https:\/\/bloomgauge\.io\/#release"\/>/,
  );
  assert.match(
    mac,
    /<button type="button" class="action add-mac-copy">[\s\S]*?Copy link<\/span><\/button>/,
  );
  assert.match(
    mac,
    /<button type="button" class="action add-mac-share">[\s\S]*?Share…<\/button>/,
  );
  assert.match(
    mac,
    /<img src="\/api\/add-another-mac\/qr\.png" alt="QR code for the BloomGauge download link" width="164" height="164"\/>/,
  );
  assert.ok(mac.includes(`<figcaption>${text.qrCaption}</figcaption>`));
  // The phone: its own share sheet, no QR code (it is the device that would scan it).
  const phone = panel({ share: 'browser', qr: false });
  assert.match(phone, /add-mac-share/);
  assert.doesNotMatch(phone, /<img|figcaption/);
  // Nowhere to share: Copy link only.
  const plain = panel({ share: null, qr: false });
  assert.match(plain, /add-mac-copy/);
  assert.doesNotMatch(plain, /add-mac-share|<img/);
  // The buttons call the tested actions; the QR code shows in BloomGauge on the Mac only.
  const sheet = read('components/dashboard/add-another-mac.tsx');
  assert.match(sheet, /onClick=\{\(\) => void copy\(\)\}/);
  assert.match(sheet, /if \(await copyAddAnotherMacLink\(\)\) \{/);
  assert.match(
    sheet,
    /onClick=\{\(event\) => void shareLink\(event\.currentTarget\)\}/,
  );
  assert.match(sheet, /await shareAddAnotherMacLink\(\{\s*left: r\.left,/);
  assert.match(
    sheet,
    /<AddAnotherMacPanel share=\{share\} qr=\{share === 'mac'\} \/>/,
  );
  assert.match(sheet, /const share = open \? shareWay\(\) : null;/);
});

test('where it shows: My Macs above the Tailscale steps, More, and Overview', () => {
  const macs = read('components/dashboard/my-macs.tsx');
  // 1.62 polish: a row in the More Macs card, above the Connect a Mac row that folds the
  // steps (Tailscale among them).
  const button = macs.indexOf('<AddAnotherMacRow />');
  assert.ok(button > 0);
  const panel = macs.indexOf('label="Connect a Mac"');
  assert.ok(panel > button);
  assert.ok(macs.indexOf('Install Tailscale on every Mac') > panel);
  assert.match(
    macs,
    /<ActionRow\s+label=\{addAnotherMacText\.button\}\s+line=\{addAnotherMacText\.moreDetail\}\s+action=\{addAnotherMacText\.rowAction\}\s+onAction=\{\(\) => setOpen\(true\)\}/,
  );
  assert.match(
    macs,
    /<AddAnotherMacSheet open=\{open\} onOpenChange=\{setOpen\} \/>/,
  );
  // Oct 30 pass: no longer on the More hub; All Macs has it.
  const more = read('components/dashboard/app-navigation.tsx');
  assert.doesNotMatch(more, /addAnotherMac|AddAnotherMacSheet/);
  // Overview, with the star card's "earning" readings; the star card stays last.
  const page = read('app/page.tsx');
  assert.match(
    page,
    /<AddAnotherMacCard\s+active=\{navigation\.screen === 'overview' && !paused\}\s+earning=\{earning\}\s*\/>\s*\{\/\*[^*]*\*\/\}\s*<ActivitySharingAsk\s+active=\{navigation\.screen === 'overview' && !paused\}\s*\/>\s*<UsageInvitation/,
  );
  assert.match(page, /<StarPrompt[\s\S]*?\/>\s*<\/AppScreen>/);
});

test('no network calls: only this Mac’s own card state and QR code', async () => {
  const sources = [
    'lib/add-another-mac.ts',
    'components/dashboard/add-another-mac.tsx',
  ].map(read);
  for (const source of sources) {
    for (const call of source.matchAll(/fetch\(([^,)]+)/g))
      assert.equal(call[1], "'/api/add-another-mac'");
    assert.doesNotMatch(
      source,
      /sendBeacon|XMLHttpRequest|WebSocket|EventSource|window\.open|location\.(href|assign)|new Image\(/,
    );
  }
  // Copy and share never fetch anything.
  const realFetch = globalThis.fetch;
  globalThis.fetch = () => assert.fail('a network call');
  try {
    await copyAddAnotherMacLink({
      navigator: { clipboard: { writeText: async () => {} } },
    });
    await shareAddAnotherMacLink(rect, {
      navigator: { share: async () => {} },
    });
    await shareAddAnotherMacLink(rect, {
      webkit: { messageHandlers: { bloomShare: { postMessage() {} } } },
    });
    panel({ share: 'mac', qr: true });
  } finally {
    globalThis.fetch = realFetch;
  }
});
