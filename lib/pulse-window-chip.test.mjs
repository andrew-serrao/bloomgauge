// The window Now ¢/h averages, right under the meter (Andrew, Oct 7: "Can we make the pulse
// timeframe change option more obvious?"): four short choices (or one compact chip in a
// phone's half-width column), the one place to change the saved choice (1.62 polish: Pulse
// settings no longer repeat it), and an ⓘ that names the window and says the hour graph's
// line is a 60-second reading. Rendered with React on the server; no app, no network.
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
    // A component's own stylesheet (the bundler's job): nothing to run here.
    if (url.startsWith(root.href) && url.endsWith('.css'))
      return { format: 'module', source: '', shortCircuit: true };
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

const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const lib = await import(pathToFileURL(project + 'lib/earnings-pulse.ts').href);
const { PulseWindowChoice } = await import(
  pathToFileURL(project + 'components/dashboard/pulse-window-choice.tsx').href
);
const {
  PULSE_WINDOW_CONTROL_LABEL,
  STEADY_PULSE_WINDOW,
  pulseRateText,
  pulseWindowAbout,
  pulseWindowChipLabel,
  pulseWindowTag,
  pulseWindowChips,
  pulseWindowKey,
  pulseWindowOptions,
  savePulseWindow,
} = lib;

const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
const fakeStorage = (initial = {}) => {
  const data = { ...initial };
  return {
    data,
    getItem: (key) => (key in data ? data[key] : null),
    setItem: (key, value) => {
      data[key] = String(value);
    },
    removeItem: (key) => {
      delete data[key];
    },
  };
};
// The element tree PulseWindowChoice returns (it has no hooks), flattened.
const elements = (node, out = []) => {
  if (Array.isArray(node)) for (const n of node) elements(n, out);
  else if (node && typeof node === 'object' && node.props) {
    out.push(node);
    elements(node.props.children, out);
  }
  return out;
};
const text = (node) =>
  Array.isArray(node)
    ? node.map(text).join('')
    : typeof node === 'string' || typeof node === 'number'
      ? String(node)
      : node?.props
        ? text(node.props.children)
        : '';
const buttons = (value, onChange = () => {}) =>
  elements(PulseWindowChoice({ value, onChange })).filter(
    (e) => e.type === 'button',
  );
const render = (value) =>
  renderToStaticMarkup(
    React.createElement(PulseWindowChoice, { value, onChange: () => {} }),
  );

test('four windows, shortest first, in short words; the same four the saved choice accepts', () => {
  assert.deepEqual(
    pulseWindowChips.map((c) => [c.value, c.label]),
    [
      ['60', '1 min'],
      ['300', '5 min'],
      ['1800', '30 min'],
      ['3600', '1 h'],
    ],
  );
  assert.deepEqual(
    pulseWindowChips.map((c) => c.value).sort(),
    pulseWindowOptions.map((o) => o.value).sort(),
  );
  // The default stays the steady 30 minutes.
  assert.equal(STEADY_PULSE_WINDOW, '1800');
  assert.equal(pulseWindowChipLabel(null), '30 min');
  assert.equal(pulseWindowChipLabel('900'), '30 min');
  assert.equal(pulseWindowChipLabel('3600'), '1 h');
  // Not "Now ¢/h": that name is the 30 minutes only (glossary).
  assert.equal(PULSE_WINDOW_CONTROL_LABEL, 'Average ¢/h over');
});

test('the control renders the four options with the chosen one pressed, and the compact chip', () => {
  const html = render('1800');
  assert.match(
    html,
    /<div class="demand-glance-ranges pulse-window-ranges" role="group" aria-label="Average ¢\/h over">/,
  );
  const pressed = [...html.matchAll(/<button type="button" aria-pressed="(true|false)">([^<]+)<\/button>/g)].map(
    (m) => [m[2], m[1]],
  );
  assert.deepEqual(pressed, [
    ['1 min', 'false'],
    ['5 min', 'false'],
    ['30 min', 'true'],
    ['1 h', 'false'],
  ]);
  // The small "avg" before the row, and the phone's chip: "30 min avg" with the same name.
  assert.match(html, /<span class="pulse-window-prefix" aria-hidden="true">avg<\/span>/);
  assert.match(html, /aria-label="Average ¢\/h over: 30 min"/);
  assert.match(html, /class="[^"]*pulse-window-chip[^"]*"/);
  assert.match(html, /<span>30 min avg<\/span>/);
  // Another saved window shows as pressed in both.
  const short = render('300');
  assert.match(short, /aria-pressed="true">5 min</);
  assert.equal(short.split('aria-pressed="true"').length, 2);
  assert.match(short, /<span>5 min avg<\/span>/);
});

test('pressing a window sets it and saves it for this device', () => {
  const storage = fakeStorage();
  let value = readValue();
  function readValue() {
    return lib.readPulseWindow(storage.getItem(pulseWindowKey));
  }
  // The card's setter: savePulseWindow then the state (earnings-pulse.tsx choosePulseWindow).
  const choose = (next) => {
    value = savePulseWindow(next, storage);
  };
  assert.equal(value, '1800');
  const row = buttons(value, choose);
  assert.deepEqual(
    row.map((b) => text(b.props.children)),
    ['1 min', '5 min', '30 min', '1 h'],
  );
  row.find((b) => text(b.props.children) === '5 min').props.onClick();
  assert.equal(value, '300');
  assert.equal(storage.data[pulseWindowKey], '300');
  // Re-rendered with the new value: 5 min is the pressed one.
  assert.deepEqual(
    buttons(value, choose).map((b) => b.props['aria-pressed']),
    [false, true, false, false],
  );
  buttons(value, choose)
    .find((b) => text(b.props.children) === '1 h')
    .props.onClick();
  assert.equal(storage.data[pulseWindowKey], '3600');
  assert.equal(readValue(), '3600');
  // The chip's menu calls the same setter.
  const select = elements(PulseWindowChoice({ value, onChange: choose })).find(
    (e) => typeof e.props.onValueChange === 'function',
  );
  select.props.onValueChange('60');
  assert.equal(storage.data[pulseWindowKey], '60');
  select.props.onValueChange(null);
  assert.equal(storage.data[pulseWindowKey], '60');
  // Junk falls back to the steady default; a storage that throws still sets the window.
  assert.equal(savePulseWindow('900', storage), '1800');
  assert.equal(
    savePulseWindow('300', {
      setItem() {
        throw new Error('private mode');
      },
    }),
    '300',
  );
  assert.equal(savePulseWindow('300', null), '300');
});

test('the ⓘ names the window and says the hour graph line is a 60-second reading', () => {
  assert.equal(
    pulseWindowAbout('1800'),
    'Now ¢/h is the average over the last 30 minutes, as in the menu bar and All Macs. Pick 1 min, 5 min or 1 h under the number to see another window; the number then says which (“per hour · 5 min”). The per hour line on the hour graph is a 60-second reading, so it moves first and Now ¢/h catches up.',
  );
  // Another window is never called Now ¢/h (nightly check Oct 8: the menu bar, My Macs and the
  // glossary say Now ¢/h is the 30 minutes).
  assert.equal(
    pulseWindowAbout('300'),
    'This number is the average over the last 5 minutes (“per hour · 5 min”). Now ¢/h is always the last 30 minutes, as in the menu bar and All Macs: pick 30 min under the number to see it. The per hour line on the hour graph is a 60-second reading, so it moves first and this number catches up.',
  );
  assert.match(pulseWindowAbout('3600'), /^This number is the average over the last hour \(“per hour · 1 h”\)\. Now ¢\/h is always the last 30 minutes/);
  assert.match(
    pulseWindowAbout('60'),
    /^This number is the average over the last minute \(“per hour · 1 min”\)\. .* The per hour line on the hour graph is the same 60-second reading\.$/,
  );
  for (const w of ['60', '300', '3600'])
    assert.doesNotMatch(pulseWindowAbout(w), /Now ¢\/h is the average/);
  assert.equal(pulseWindowAbout(undefined), pulseWindowAbout('1800'));
});

test('Now ¢/h is the 30 minutes; another window labels the number with itself', () => {
  assert.equal(pulseWindowTag('1800'), '');
  assert.equal(pulseWindowTag(undefined), '');
  assert.equal(pulseWindowTag('300'), '5 min');
  assert.equal(pulseWindowTag('60'), '1 min');
  assert.equal(pulseWindowTag('3600'), '1 h');
  assert.equal(pulseRateText('1800', '20.53¢'), 'Now 20.53¢ per hour');
  assert.equal(pulseRateText('300', '20.53¢'), '20.53¢ per hour, 5 min average');
});

test('on the Pulse card: under the × line, the one window control, the ⓘ updated', async () => {
  const stored = fakeStorage({ [pulseWindowKey]: '300' });
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    value: stored,
    configurable: true,
    writable: true,
  });
  try {
    const { EarningsPulse } = await import(
      pathToFileURL(project + 'components/dashboard/earnings-pulse.tsx').href
    );
    const { AppNavigationProvider } = await import(
      pathToFileURL(project + 'components/dashboard/app-navigation.tsx').href
    );
    const at = 1791403200;
    const win = (rate, seconds) => ({ ratePerHour: rate, microUsd: 1, seconds, end: at });
    const pulse = {
      at,
      streamId: 's',
      sessionId: 1,
      status: 'live',
      models: ['gemma-4-26b-qat-4bit'],
      updatedAt: at,
      pollSeconds: 1,
      cacheSeconds: 20,
      windows: { 60: win(0.23, 60), 300: win(0.2, 300), 1800: win(0.19, 1800), 3600: win(0.17, 3600) },
      baseline: { ratePerHour: 0.16, hours: 40, models: ['gemma-4-26b-qat-4bit'], scope: 'model' },
      sessionMicroUsd: 1000,
      events: [],
    };
    const html = renderToStaticMarkup(
      React.createElement(
        AppNavigationProvider,
        null,
        React.createElement(EarningsPulse, { pulse, paused: false, connected: true, at }),
      ),
    );
    // The saved 5 minutes: pressed under the meter and on the chip.
    assert.match(html, /aria-pressed="true">5 min</);
    assert.match(html, /<span>5 min avg<\/span>/);
    // Pulse settings no longer repeat the window or the ¢ / $ choice (1.62 polish).
    assert.doesNotMatch(html, /Last 5 minutes · jumps when requests finish/);
    assert.doesNotMatch(html, /Last 30 minutes · steady/);
    assert.doesNotMatch(html, /Cents per hour · 20\.53¢|Dollars per hour · \$0\.21/);
    assert.match(html, /Normal at this hour · all models/);
    // The meter reads that window: 20.00¢ (the 5-minute rate), not the 30-minute 19.00¢, and
    // says so; it isn't called Now (Now ¢/h is the 30 minutes everywhere).
    assert.match(html, /20\.00¢ per hour, 5 min average/);
    assert.match(html, /per hour · 5 min<svg/);
    assert.doesNotMatch(html, /Now 20\.00¢/);
    // Under the × line, before the tokens column.
    const ratio = html.indexOf('pulse-comparison-meter');
    const control = html.indexOf('class="pulse-window"');
    const side = html.indexOf('class="pulse-side"');
    assert.ok(ratio > 0 && ratio < control && control < side);
    // The ⓘ names the window.
    assert.match(html, /This number is the average over the last 5 minutes \(“per hour · 5 min”\)\. Now ¢\/h is always the last 30 minutes/);
    assert.match(html, /a 60-second reading, so it moves first/);
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else delete globalThis.localStorage;
  }
  // One state, one setter, one control: the chips under the number (1.62 polish: Pulse
  // settings keep only Compare ¢/h with, no "Average ¢/h over" or "Show Now in").
  const pulse = read('components/dashboard/earnings-pulse.tsx');
  assert.match(
    pulse,
    /<PulseWindowChoice\s+value=\{windowSeconds\}\s+onChange=\{choosePulseWindow\}\s*\/>/,
  );
  assert.doesNotMatch(pulse, /PULSE_WINDOW_CONTROL_LABEL|pulseWindowOptions/);
  assert.doesNotMatch(pulse, /label="Show Now in"/);
  const settings = pulse.slice(pulse.indexOf('className="pulse-settings-details"'));
  assert.deepEqual(
    [...settings.matchAll(/<Choice\s+label="([^"]+)"/g)].map((m) => m[1]),
    ['Compare ¢/h with'],
  );
  assert.match(settings, /aria-label="Reference dollars per hour"/);
  // Tapping the number still switches ¢ and $.
  assert.match(
    pulse,
    /choosePaceUnit\(paceUnit === 'cents' \? 'dollars' : 'cents'\)/,
  );
  assert.match(pulse, /setWindowSeconds\(savePulseWindow\(value, storage\)\)/);
  assert.match(pulse, /<p>\{pulseWindowAbout\(windowSeconds\)\}<\/p>/);
});

test('small on a phone: one row where it fits, else one chip; no wrapping', () => {
  const css = read('app/globals.css');
  assert.match(css, /\.pulse-window \{\s*container: pulse-window \/ inline-size;/);
  assert.match(
    css,
    /@container pulse-window \(max-width: 239px\) \{\s*\.pulse-window-row \{\s*display: none;\s*\}\s*\.pulse-window-chip\[data-slot='select-trigger'\] \{\s*display: inline-flex;/,
  );
  assert.match(css, /\.pulse-window-ranges button \{[^}]*white-space: nowrap;/);
  // The phone's 44 px select rule doesn't make the chip a big control.
  assert.match(css, /\.pulse-window-chip\[data-slot='select-trigger'\] \{[^}]*min-height: 30px;/);
});
