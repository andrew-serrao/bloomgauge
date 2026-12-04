// The fleet table (more than a dozen Macs): its strip, rows, states, links and pager, rendered
// with React on the server. No network, no app.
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
const { FleetTable, rowState, nowCents } = await import(
  pathToFileURL(project + 'components/dashboard/fleet-table.tsx').href
);
const { NO_QUERY } = await import(pathToFileURL(project + 'lib/fleet.ts').href);

const row = (over = {}) => ({
  installation: 'a'.repeat(32),
  name: 'Mac 1',
  local: false,
  url: 'https://m1.tail.ts.net:8443',
  status: 'connected',
  state: 'Serving',
  group: 'serving',
  reason: null,
  class: 'M1 Max · 64 GB',
  models: ['gemma'],
  modelCount: 1,
  ratePerHour: 0.019,
  rateWindowSeconds: 1800,
  knownInferenceUsd: 0.4,
  included: true,
  at: 1800000000,
  optimizer: 'demand',
  strategy: 'manager',
  ...over,
});
const counts = {
  serving: 440,
  idle: 20,
  starting: 5,
  stopped: 5,
  attention: 30,
};
const props = (over = {}) => ({
  counts,
  chips: [{ label: 'M1 Max · 64 GB', count: 400 }],
  models: [
    { model: 'gemma', macs: [], count: 480, ratePerHour: 1, demand: null },
  ],
  page: {
    at: 1,
    hours: 24,
    canManage: true,
    total: 500,
    matched: 500,
    offset: 0,
    limit: 25,
    sort: 'attention',
    rows: [row()],
  },
  query: NO_QUERY,
  onQuery() {},
  range: 'last 24 hours',
  live: true,
  canManage: true,
  saving: false,
  onRemove() {},
  ...over,
});
const render = (over) =>
  renderToStaticMarkup(React.createElement(FleetTable, props(over)));

test('the strip counts the Macs by state in the glossary words', () => {
  const html = render();
  assert.match(html, /Serving <b>440<\/b>/);
  assert.match(html, /Waiting for paid jobs <b>20<\/b>/);
  assert.match(html, /Starting <b>5<\/b>/);
  assert.match(html, /Stopped <b>5<\/b>/);
  assert.match(html, /Needs attention <b>30<\/b>/);
  assert.doesNotMatch(html, />Idle</);
  const on = render({ query: { ...NO_QUERY, state: 'attention' } });
  assert.match(on, /aria-pressed="true"[^>]*>Needs attention/);
  assert.match(on, /Clear/);
  assert.doesNotMatch(render(), />Clear</);
});

test('a row opens that Mac, this Mac is plain text, a changed identity is not opened', () => {
  const html = render({
    page: {
      ...props().page,
      rows: [
        row({ name: 'Studio 7' }),
        row({
          installation: 'b'.repeat(32),
          name: 'Desk',
          local: true,
          url: null,
        }),
        row({
          installation: 'c'.repeat(32),
          name: 'Moved',
          status: 'identity-changed',
          state: null,
        }),
      ],
    },
  });
  assert.match(
    html,
    /href="https:\/\/m1\.tail\.ts\.net:8443\/\?screen=overview"[^>]*aria-label="Open Studio 7"/,
  );
  assert.doesNotMatch(html, /Open Desk|Open Moved/);
  assert.match(html, /<strong>Desk<\/strong><small> This Mac<\/small>/);
  assert.match(html, /Mac identity changed/);
  // Remove sits on the other Macs only, and only where connections can be managed.
  assert.equal((html.match(/>Remove</g) || []).length, 2);
  assert.doesNotMatch(render({ canManage: false }), />Remove</);
});

test('the state word for each kind of row', () => {
  assert.equal(rowState(row(), true), 'Serving');
  assert.equal(
    rowState(row({ state: 'Idle', group: 'idle' }), true),
    'Waiting for paid jobs',
  );
  assert.equal(
    rowState(row({ status: 'connecting', state: null }), true),
    'Connecting',
  );
  assert.equal(
    rowState(row({ status: 'unreachable', state: "Can't reach" }), true),
    "Can't reach",
  );
  assert.equal(
    rowState(row({ status: 'duplicate-device', state: null }), true),
    'Duplicate device',
  );
  // The display has no current reading: the last ones, whatever the word was.
  assert.equal(rowState(row(), false), 'Last readings');
  assert.match(
    rowState(row({ status: 'stale', state: 'Offline', at: 1 }), true),
    /^Offline \d+[mhd]$/,
  );
});

test("pace is the hero's cents, pay is money, and a Mac with no reading shows dashes", () => {
  assert.equal(nowCents(null), '—');
  assert.equal(nowCents(NaN), '—');
  const html = render({
    page: {
      ...props().page,
      rows: [row({ ratePerHour: null, knownInferenceUsd: null })],
    },
  });
  assert.match(html, /—<small>\/h<\/small>/);
  // Not live: no pace, even for a connected row.
  assert.match(render({ live: false }), /—<small>\/h<\/small>/);
});

test('the pager and the empty table', () => {
  const html = render();
  assert.match(html, /1–1 of 500/);
  assert.match(html, /disabled=""[^>]*>Previous/);
  assert.doesNotMatch(html, /disabled=""[^>]*>Next/);
  const last = render({
    page: { ...props().page, offset: 475, matched: 476, rows: [row()] },
  });
  assert.match(last, /476–476 of 476/);
  assert.match(last, /disabled=""[^>]*>Next/);
  const none = render({
    page: { ...props().page, matched: 0, rows: [] },
    query: { ...NO_QUERY, q: 'zzz' },
  });
  assert.match(none, /No Macs match\./);
  assert.match(none, /0 of 0/);
  assert.match(render({ page: null }), /Loading your Macs…/);
});

test('columns sort and say which way', () => {
  const html = render({ query: { ...NO_QUERY, sort: 'now' } });
  assert.match(html, /aria-sort="descending"[^>]*><button[^>]*>Now ↓/);
  assert.match(html, /aria-sort="none"[^>]*><button[^>]*>Mac</);
  assert.match(html, /Inference · last 24 hours/);
  const asc = render({ query: { ...NO_QUERY, sort: 'name', dir: 'asc' } });
  assert.match(asc, /aria-sort="ascending"[^>]*><button[^>]*>Mac ↑/);
  // The phone's sort menu offers the same, attention first.
  assert.match(
    html,
    /<option value="attention">Needs attention first<\/option>/,
  );
});

test('a Mac held on purpose reads Paused for power and is no problem (Andrew, Oct 27)', () => {
  const held = (pause, over = {}) =>
    row({ state: 'Stopped', group: 'stopped', reason: 'by-you', pause, ...over });
  assert.equal(rowState(held('battery'), true), 'Paused for power');
  assert.equal(rowState(held('user'), true), 'Paused by you');
  assert.equal(rowState(held('addon'), true), 'Paused by an add-on');
  // Your own Stop, an older BloomGauge's row (no key) and an unknown key read as before.
  assert.equal(rowState(held(undefined), true), 'Stopped');
  assert.equal(rowState(held(null), true), 'Stopped');
  assert.equal(rowState(held('phone'), true), 'Stopped');
  // Only a Mac that is Stopped and connected: the reading's age and a stale row still win.
  assert.equal(rowState(held('battery'), false), 'Last readings');
  assert.match(
    rowState(held('battery', { status: 'stale', state: 'Offline', at: 1 }), true),
    /^Offline /,
  );
  const chip = (r) =>
    render({ page: { ...props().page, rows: [r] } }).match(
      /<span class="mac-status[^"]*"([^>]*)>([^<]*)</,
    );
  const paused = chip(held('battery'));
  assert.equal(paused[2], 'Paused for power');
  assert.doesNotMatch(paused[1], /attention/);
  const stopped = chip(held(undefined));
  assert.equal(stopped[2], 'Stopped');
  assert.match(stopped[1], /data-tone="attention"/);
});
