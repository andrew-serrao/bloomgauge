// The rows of the Network demand card (Andrew Oct 22: "the large time period bars aren't very
// informative"): all models together, then each model on its own scale, the numbers beside them
// for the whole period or for the one bar picked, one slider a keyboard can use. Rendered with
// React on the server; no app, no network.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

process.env.TZ = 'America/Chicago';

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
const { NetworkDemandBars, barLabel, compact } = await import(
  pathToFileURL(project + 'components/dashboard/network-demand-bars.tsx').href
);

const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
const SLOT = 6 * 3600;
// Fri Oct 16 2026, 00:00 in Chicago (CDT)
const FRIDAY = Date.UTC(2026, 9, 16, 5) / 1000;
const buckets = [0, 1, 2].map((i) => ({
  from: FRIDAY + i * SLOT,
  to: FRIDAY + (i + 1) * SLOT,
  values: {},
  partial: i === 2,
}));
const lines = [
  {
    id: 'all',
    label: 'All models',
    color: 'var(--text-2)',
    values: [15000, null, 6000],
  },
  {
    id: 'a',
    label: 'Alpha 9B',
    color: 'var(--c-199e70)',
    values: [10000, null, 1000],
  },
  {
    id: 'b',
    label: 'Beta',
    color: 'var(--c-d95926)',
    values: [5000, null, 2000],
  },
  {
    id: 'other',
    label: 'Other models',
    color: 'var(--c-899da8)',
    values: [0, null, 3000],
  },
];
const week = {
  last: 800,
  before: 1000,
  models: {
    a: { last: 100, before: 400, change: -0.75 },
    b: { last: 500, before: 450, change: 0.111 },
    x: { last: 100, before: 100, change: 0 },
    y: { last: 100, before: 450, change: -0.7 },
  },
};
const render = (props = {}) =>
  renderToStaticMarkup(
    React.createElement(NetworkDemandBars, {
      lines,
      buckets,
      unit: '6h',
      measure: 'requests',
      picked: null,
      onPick() {},
      week,
      rest: ['x', 'y'],
      older: null,
      facts: null,
      ...props,
    }),
  );
/** The text of every cell of one column in the rows (not the header). */
const column = (html, name) =>
  [
    ...html.matchAll(
      new RegExp(
        `class="network-demand-${name}"[^>]*role="cell"[^>]*>([^<]*)<`,
        'g',
      ),
    ),
  ].map((m) => m[1]);

test('a header names the columns and a row holds a name, three numbers and its bars', () => {
  const html = render();
  assert.match(html, /role="table" aria-label="Demand by model"/);
  for (const head of ['Model', 'Over time', 'Requests', 'Share', 'Week'])
    assert.match(html, new RegExp(`role="columnheader"[^>]*>${head}<`), head);
  assert.equal(html.match(/role="row"/g).length, 1 + lines.length);
  assert.deepEqual(
    [
      ...html.matchAll(
        /class="network-demand-name"[^>]*><i[^>]*><\/i><span>([^<]*)</g,
      ),
    ].map((m) => m[1]),
    ['All models', 'Alpha 9B', 'Beta', 'Other models'],
  );
  // only the first row is the total
  assert.equal(html.match(/data-all/g).length, 1);
  assert.match(html, /data-all=""[^>]*>(?:(?!role="row").)*All models/);
  // one run of bars for each, named for a screen reader with its tallest bar
  assert.equal(html.match(/role="img"/g).length, lines.length);
  for (const peak of ['peak 15k', 'peak 10k', 'peak 5k', 'peak 3k'])
    assert.match(html, new RegExp(peak), peak);
});

test('the numbers are the whole period, or the one bar picked, and the share follows the first row', () => {
  const whole = render();
  assert.deepEqual(column(whole, 'num'), ['21k', '11k', '7k', '3k']);
  assert.deepEqual(column(whole, 'share'), ['100%', '52%', '33%', '14%']);
  const third = render({ picked: 2 });
  assert.deepEqual(column(third, 'num'), ['6k', '1k', '2k', '3k']);
  assert.deepEqual(column(third, 'share'), ['100%', '17%', '33%', '50%']);
  // a bar nothing was recorded in has no reading, never zero
  const gap = render({ picked: 1 });
  assert.deepEqual(column(gap, 'num'), ['—', '—', '—', '—']);
  assert.deepEqual(column(gap, 'share'), ['—', '—', '—', '—']);
});

test('the week change is the last 7 days against the 7 before, steady is flat, Other sums its models', () => {
  const html = render();
  assert.deepEqual(column(html, 'change'), ['−20%', '−75%', '+11%', '−64%']);
  assert.deepEqual(
    [
      ...html.matchAll(/class="network-demand-change"[^>]*data-tone="(\w+)"/g),
    ].map((m) => m[1]),
    ['down', 'down', 'up', 'down'],
  );
  assert.match(html, /title="The last 7 days against the 7 before"/);
  const none = render({ week: null });
  assert.deepEqual(column(none, 'change'), ['—', '—', '—', '—']);
});

test('one slider, on the first row, says what is picked; a name opens its row', () => {
  const whole = render();
  assert.equal(whole.match(/type="range"/g).length, 1);
  assert.match(whole, /max="2"/);
  assert.match(whole, /aria-label="Inspect network demand"/);
  assert.match(whole, /aria-valuetext="Whole period, 21k requests"/);
  const picked = render({ picked: 2 });
  assert.match(
    picked,
    /aria-valuetext="Fri, Oct 16, 12 PM to 6 PM, 6,000 requests, partial"/,
  );
  assert.match(picked, /value="2"/);
  assert.match(render({ picked: 1 }), /no reading/);
  // every name is a button that says whether its row is enlarged
  assert.equal(
    whole.match(/class="network-demand-name" aria-expanded="false"/g).length,
    4,
  );
  assert.doesNotMatch(whole, /aria-expanded="true"/);
  // the slider is left out of a card with no bars
  assert.doesNotMatch(
    render({ buckets: [], lines: lines.map((l) => ({ ...l, values: [] })) }),
    /type="range"/,
  );
});

test('a bar is told as the time it spans, the numbers as compact counts', () => {
  const at = FRIDAY + 12 * 3600;
  assert.match(
    barLabel('6h', { from: at, to: at + SLOT }),
    /Fri.*Oct.*16.*12.*to.*6/,
  );
  assert.match(barLabel('hour', { from: at, to: at + 3600 }), /Oct.*16.*12/);
  assert.match(barLabel('day', { from: at, to: at + 86400 }), /Fri.*Oct.*16/);
  assert.match(
    barLabel('week', { from: at, to: at + 7 * 86400 }),
    /^Week of .*Oct.*16/,
  );
  assert.deepEqual([999, 1500, 15370000].map(compact), [
    '999',
    '1.5k',
    '15.37M',
  ]);
});

test('the rows draw every bar, dim the rest of a picked one, and keep to the app’s colour tokens', () => {
  const bars = (html) => html.match(/<rect [^>]*fill="var\(/g)?.length ?? 0;
  // 3 bars a row, the middle one with no reading (a dashed mark, not a bar): 2 bars x 4 rows
  assert.equal(bars(render()), 8);
  assert.equal(render().match(/network-demand-pick/g), null);
  const picked = render({ picked: 0 });
  assert.equal(bars(picked), 8);
  // the picked bar's band is marked in every row, and the other bars dim
  assert.equal(picked.match(/class="network-demand-pick"/g).length, 4);
  assert.equal(picked.match(/opacity="0.3"/g).length, 4);
  assert.equal(render().match(/class="network-demand-gap"/g).length, 4);
  // the day that has only partly happened is drawn fainter
  assert.equal(render().match(/opacity="0.6"/g).length, 4);
  const src = read('components/dashboard/network-demand-bars.tsx');
  const css = read('components/dashboard/network-demand.css');
  // a colour is a token (theme-aware), never a literal
  assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b|rgba?\(/);
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba?\(/);
});

test('in tokens the numbers say so; a labelled model wears its chip; a dashed line marks the older file', () => {
  const tokens = render({ measure: 'tokens' });
  assert.match(tokens, /role="columnheader"[^>]*>Tokens</);
  assert.match(tokens, /aria-valuetext="Whole period, 21k tokens"/);
  assert.match(tokens, /aria-label="Alpha 9B tokens, peak 10k"/);
  const fact = (label) => ({
    label,
    requests: null,
    turnedAway: null,
    reason: null,
    machines: null,
    busy: null,
    prompt: null,
    completion: null,
    short: { hours: 0, of: 0 },
  });
  const facts = {
    models: { a: fact('needs_machines'), b: fact('balanced') },
  };
  const labelled = render({ facts });
  assert.deepEqual(
    [
      ...labelled.matchAll(
        /class="network-demand-chip" data-tone="(\w+)">([^<]*)</g,
      ),
    ].map((m) => [m[1], m[2]]),
    [['short', 'Needs machines']],
  );
  // the older file ends a third of the way into the second bar: on All, Alpha and Other (x)
  const older = {
    until: FRIDAY + SLOT + 2 * 3600,
    models: ['a', 'x'],
    all: true,
  };
  const marked = render({ older });
  assert.equal(marked.match(/class="network-demand-older"/g).length, 3);
  assert.match(marked, /class="network-demand-older" x1="133\.3+\d*"/);
  assert.equal(render().match(/network-demand-older/g), null);
});

test('the Manager’s check for each model carries its Darkbloom day, without tokens', async () => {
  const { DarkbloomDay } = await import(
    pathToFileURL(project + 'components/dashboard/demand-auto.tsx').href
  );
  const day = (value) =>
    renderToStaticMarkup(React.createElement(DarkbloomDay, { value }));
  assert.equal(
    day({
      label: 'crowded',
      turnedAway: 0,
      machines: 52.6,
      busy: 0.03,
      prompt: 900,
      completion: 120,
      short: { hours: 0, of: 12 },
    }),
    '<p class="small">Darkbloom, last 24 h: Crowded · 53 machines, 3% busy</p>',
  );
  // Without a fresh reading (or from an older Mac): nothing.
  for (const value of [undefined, null, {}, 'crowded']) assert.equal(day(value), '');
  const panel = read('components/dashboard/demand-auto.tsx');
  assert.match(panel, /<\/p>\s+<DarkbloomDay value=\{row\.darkbloom\} \/>\s+<dl>/);
});
