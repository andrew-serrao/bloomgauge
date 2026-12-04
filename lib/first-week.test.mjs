// The first-week card (1.61.2; user enablement, Oct 16: "a dismissible first-week card.
// It lists what has unlocked and what is next, and retires at day 9"). Its day count, its two
// rows and their words, where "Hide" is kept, and that the card is no longer mounted (1.62
// polish). The card itself is checked in a browser (the PR's screenshots). No app, no network.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

// Days are the person's own local calendar days, including the 25 and 23 hour ones.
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

const load = (file) => import(pathToFileURL(project + file).href);
const read = (file) =>
  fs.readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const lib = await load('lib/first-week.ts');
const store = await load('lib/first-week-store.ts');
const tourStore = await load('lib/tour-store.ts');
const daily = await load('lib/daily-earnings.ts');
const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { FirstWeekPanel } = await load(
  'components/dashboard/first-week-panel.tsx',
);

// A local time in Unix seconds (October 2026, Chicago, unless a month is given).
const at = (day, hour = 12, minute = 0, month = 10) =>
  new Date(2026, month - 1, day, hour, minute).getTime() / 1000;
const first = at(1, 9); // the first recorded moment: Oct 1, 9:00 AM

// --- which day it is ---------------------------------------------------------------------
test('the card is there on days 1 to 8 of the recorded history and gone on day 9', () => {
  assert.equal(lib.FIRST_WEEK_END_DAY, 9);
  assert.equal(lib.FIRST_WEEK_END_DAY, daily.TIER_MIN_DAYS + 2);
  const view = (now) =>
    lib.firstWeekView({ historyStart: first, completeDays: 0, hours: 0, now });
  for (let day = 1; day <= 8; day++)
    assert.equal(view(at(day, 12)).day, day, `Oct ${day}`);
  assert.equal(view(at(9, 0, 5)), null, 'day 9 begins at midnight');
  assert.equal(view(at(9, 12)), null);
  assert.equal(view(at(20, 12)), null);
  // The last minute of day 8 still shows.
  assert.equal(view(at(8, 23, 59)).day, 8);
});

test('days are local calendar days: a 25 or 23 hour day counts once', () => {
  // Clocks went back on Nov 1, 2026 (25 hours) and forward on Mar 8, 2026 (23 hours).
  assert.equal(lib.firstWeekDay(at(31, 12), at(2, 0, 30, 11)), 3);
  assert.equal(lib.firstWeekDay(at(31, 23, 59), at(1, 0, 1, 11)), 2);
  assert.equal(lib.firstWeekDay(at(1, 0, 30, 11), at(1, 23, 30, 11)), 1);
  assert.equal(lib.firstWeekDay(at(7, 12, 0, 3), at(9, 0, 30, 3)), 3);
  assert.equal(lib.firstWeekDay(at(8, 0, 30, 3), at(8, 23, 30, 3)), 1);
  // The first day is day 1 from its first moment to its last, whatever the hour.
  for (const hour of [0, 3, 12, 23])
    assert.equal(lib.firstWeekDay(first, at(1, hour)), 1);
});

test('no recorded day, a day in the future, or nonsense: no card', () => {
  const rows = { completeDays: 0, hours: 0, now: at(3) };
  for (const historyStart of [null, undefined, NaN, Infinity])
    assert.equal(lib.firstWeekView({ historyStart, ...rows }), null);
  assert.equal(lib.firstWeekView({ historyStart: at(5), ...rows }), null);
  assert.equal(
    lib.firstWeekView({ historyStart: first, ...rows, now: NaN }),
    null,
  );
});

// --- the two rows ------------------------------------------------------------------------
test('the scale row counts warm hours to 24 and then reads Ready', () => {
  const row = (hours) =>
    lib
      .firstWeekView({
        historyStart: first,
        completeDays: 0,
        hours,
        now: at(1),
      })
      .rows.find((r) => r.id === 'scale');
  assert.deepEqual(row(0), {
    id: 'scale',
    label: 'Rating on your Mac’s own scale',
    have: 0,
    need: 24,
    ready: false,
    status: '24 warm hours to go',
    detail: '0 of 24 warm hours',
  });
  assert.equal(row(3).status, '21 warm hours to go');
  assert.equal(row(3).have, 3);
  // Whole hours only, as the Pulse chip counts them.
  assert.equal(row(3.9).status, '21 warm hours to go');
  assert.equal(row(23).status, '1 warm hour to go');
  assert.equal(row(23.99).status, '1 warm hour to go');
  for (const hours of [24, 24.5, 168]) {
    assert.equal(row(hours).ready, true, String(hours));
    assert.equal(row(hours).status, 'Ready');
    assert.equal(row(hours).have, 24, 'the bar never runs past full');
  }
  assert.equal(row(-5).have, 0);
  assert.equal(row(-5).status, '24 warm hours to go');
  // Unknown hours (the collector has not read them): no row, not a bar back at the start.
  for (const hours of [null, undefined, NaN])
    assert.equal(row(hours), undefined, String(hours));
});

test('the colours row counts the part day as one more day and says what the calendar says', () => {
  const row = (day, completeDays) =>
    lib
      .firstWeekView({
        historyStart: first,
        completeDays,
        hours: 24,
        now: at(day),
      })
      .rows.find((r) => r.id === 'colours');
  assert.deepEqual(row(1, 0), {
    id: 'colours',
    label: 'Day colours and End of day rating',
    have: 0,
    need: 8,
    ready: false,
    status: '8 days to go',
    detail: '8 days to go',
  });
  // Day 1 never completes, so day 2 is 7 days from the colours (day 9), then 6, 5 …
  assert.equal(row(2, 0).status, '7 days to go');
  assert.equal(row(2, 0).have, 1);
  assert.equal(row(3, 1).status, '6 days to go');
  assert.equal(row(5, 3).status, '4 days to go');
  assert.equal(row(5, 3).have, 4);
  assert.equal(row(8, 6).status, '1 day to go');
  assert.equal(row(8, 6).have, 7);
  assert.equal(row(8, 7).status, 'Ready');
  assert.equal(row(8, 7).ready, true);
  assert.equal(row(8, 7).have, 8);
  // The same count the calendar's legend gives (lib/daily-earnings coloursIn), every day.
  for (let day = 1; day <= 8; day++)
    for (let complete = 0; complete <= 7; complete++) {
      const left = daily.coloursIn(complete, day === 1);
      assert.equal(
        row(day, complete).status,
        left ? `${left} ${left === 1 ? 'day' : 'days'} to go` : 'Ready',
        `day ${day}, ${complete} complete`,
      );
    }
});

test('a missing daily reading leaves only the rows that can be read; none means no card', () => {
  const one = lib.firstWeekView({
    historyStart: first,
    completeDays: 0,
    hours: null,
    now: at(2),
  });
  assert.deepEqual(
    one.rows.map((r) => r.id),
    ['colours'],
  );
  const both = lib.firstWeekView({
    historyStart: first,
    completeDays: 2,
    hours: 5,
    now: at(4),
  });
  assert.deepEqual(
    both.rows.map((r) => r.id),
    ['scale', 'colours'],
  );
  assert.equal(
    lib.firstWeekView({
      historyStart: first,
      completeDays: null,
      hours: null,
      now: at(2),
    }),
    null,
  );
});

test('the words are short, plain, and have no em dashes', () => {
  const text = lib.firstWeekText;
  const all = [
    text.title,
    text.day(3),
    text.hide,
    text.hideLabel,
    text.scale,
    text.colours,
    text.ready,
    text.scaleToGo(1),
    text.scaleToGo(21),
    text.coloursToGo(1),
    text.coloursToGo(6),
  ];
  for (const words of all) {
    assert.doesNotMatch(words, /[—–]/, words);
    assert.ok(words.length <= 40, words);
  }
  assert.equal(text.title, 'Your first week');
  assert.equal(text.day(3), 'Day 3');
});

// --- "Hide" is kept in this browser ------------------------------------------------------------
test('hidden is read defensively and written as one small yes', () => {
  assert.equal(lib.readFirstWeekHidden(null), false);
  assert.equal(lib.readFirstWeekHidden(''), false);
  assert.equal(lib.readFirstWeekHidden('not json'), false);
  assert.equal(lib.readFirstWeekHidden('[]'), false);
  assert.equal(lib.readFirstWeekHidden('{"hidden":"yes"}'), false);
  assert.equal(lib.readFirstWeekHidden('{"hidden":false}'), false);
  assert.equal(lib.readFirstWeekHidden('{"hidden":true}'), true);
  assert.equal(lib.writeFirstWeekHidden(true), '{"hidden":true}');
  assert.equal(lib.readFirstWeekHidden(lib.writeFirstWeekHidden(true)), true);
  assert.equal(lib.readFirstWeekHidden(lib.writeFirstWeekHidden(false)), false);
  assert.equal(lib.FIRST_WEEK_KEY, 'bloom-first-week-v1');
});

test('Hide is saved, comes back with a reset, and survives blocked storage for the visit', () => {
  const saved = new Map();
  globalThis.localStorage = {
    getItem: (key) => (saved.has(key) ? saved.get(key) : null),
    setItem: (key, value) => saved.set(key, String(value)),
  };
  assert.equal(store.getFirstWeekHidden(), false);
  store.hideFirstWeek();
  assert.equal(store.getFirstWeekHidden(), true);
  assert.equal(saved.get(lib.FIRST_WEEK_KEY), '{"hidden":true}');
  // Hiding twice saves nothing new.
  saved.set('probe', 'x');
  store.hideFirstWeek();
  assert.equal(saved.get(lib.FIRST_WEEK_KEY), '{"hidden":true}');
  store.resetFirstWeek();
  assert.equal(store.getFirstWeekHidden(), false);
  assert.equal(saved.get(lib.FIRST_WEEK_KEY), '{"hidden":false}');
  // Storage that refuses: nothing throws, and the choice lasts for this visit.
  globalThis.localStorage = {
    getItem() {
      throw new Error('SecurityError');
    },
    setItem() {
      throw new Error('QuotaExceededError');
    },
  };
  store.hideFirstWeek();
  assert.equal(store.getFirstWeekHidden(), true);
  store.resetFirstWeek();
  assert.equal(store.getFirstWeekHidden(), false);
  delete globalThis.localStorage;
});

test('resetting the tour brings a hidden first-week card back, and nothing else touches it', () => {
  const saved = new Map();
  globalThis.localStorage = {
    getItem: (key) => (saved.has(key) ? saved.get(key) : null),
    setItem: (key, value) => saved.set(key, String(value)),
  };
  store.resetFirstWeek();
  store.hideFirstWeek();
  assert.equal(store.getFirstWeekHidden(), true);
  // Putting the welcome card off, or finishing a chapter, leaves the hidden card hidden.
  tourStore.hideTourWelcome();
  tourStore.finishTourChapter(1);
  assert.equal(store.getFirstWeekHidden(), true);
  tourStore.resetTour();
  assert.equal(store.getFirstWeekHidden(), false);
  assert.equal(saved.get(lib.FIRST_WEEK_KEY), '{"hidden":false}');
  delete globalThis.localStorage;
});

test('before the page is live the card reads as hidden, so it never flashes', () => {
  const Probe = () =>
    React.createElement('b', null, String(store.useFirstWeekHidden()));
  assert.match(renderToStaticMarkup(React.createElement(Probe)), /true/);
});

// --- the card's face ---------------------------------------------------------------------
test('the face: title, day, a real Hide button, and one labelled bar per row', () => {
  const view = lib.firstWeekView({
    historyStart: first,
    completeDays: 2,
    hours: 3,
    now: at(4),
  });
  let hidden = 0;
  const html = renderToStaticMarkup(
    React.createElement(FirstWeekPanel, { view, onHide: () => hidden++ }),
  );
  assert.match(
    html,
    /^<section class="first-week" aria-label="Your first week">/,
  );
  assert.match(
    html,
    /<strong>Your first week<\/strong><span class="first-week-day">Day 4<\/span>/,
  );
  // Hide is a button with its own name, not an icon alone.
  assert.match(
    html,
    /<button type="button" class="first-week-hide" aria-label="Hide this card">Hide<\/button>/,
  );
  assert.equal(hidden, 0);
  const bars = [
    ...html.matchAll(
      /<div class="first-week-bar"([^>]*)><span style="width:([\d.]+)%"><\/span><\/div>/g,
    ),
  ];
  assert.equal(bars.length, 2);
  assert.match(bars[0][1], /role="progressbar"/);
  assert.match(bars[0][1], /aria-label="Rating on your Mac’s own scale"/);
  assert.match(
    bars[0][1],
    /aria-valuemin="0" aria-valuemax="24" aria-valuenow="3"/,
  );
  assert.match(bars[0][1], /aria-valuetext="3 of 24 warm hours"/);
  assert.equal(Number(bars[0][2]), 12.5);
  assert.match(bars[1][1], /aria-label="Day colours and End of day rating"/);
  // Day 4 with 2 complete days: colours on day 9, 5 days away, 3 of 8 along.
  assert.match(bars[1][1], /aria-valuemax="8" aria-valuenow="3"/);
  assert.match(bars[1][1], /aria-valuetext="5 days to go"/);
  assert.equal(Number(bars[1][2]), 37.5);
  assert.match(html, /21 warm hours to go/);
  assert.match(html, /5 days to go/);
  assert.match(html, /data-ready="false"/);
  assert.doesNotMatch(html, /data-ready="true"/);
});

test('a row that is ready says so, with a check, and its bar is full', () => {
  const view = lib.firstWeekView({
    historyStart: first,
    completeDays: 2,
    hours: 30,
    now: at(4),
  });
  const html = renderToStaticMarkup(
    React.createElement(FirstWeekPanel, { view, onHide() {} }),
  );
  assert.match(html, /data-ready="true"/);
  assert.match(
    html,
    /<span class="first-week-status"><svg[^>]*aria-hidden="true"[^>]*>[\s\S]*?<\/svg>Ready<\/span>/,
  );
  assert.match(
    html,
    /aria-valuenow="24" aria-valuetext="24 of 24 warm hours"><span style="width:100%">/,
  );
});

// --- where it is wired in ----------------------------------------------------------------------
test('1.62 polish: the card is off My Macs (Full only, gone by day 9); its parts wait for nothing else', () => {
  const page = read('app/page.tsx');
  const home = page.slice(
    page.indexOf('<AppScreen name="overview">'),
    page.indexOf('<AppScreen name="charts">'),
  );
  // The What's new notice is in the home's one-time slot, under the cards (redesign pass 2);
  // the first-week card is not mounted anywhere.
  assert.ok(
    home.indexOf('<ReleaseNotesNotice />') > home.indexOf('<HomeGlance'),
  );
  assert.doesNotMatch(page, /<FirstWeekCard|first-week-card/);
  // Not an attention card and not a one-time turn: it never holds back or waits for the others.
  const card_ = read('components/dashboard/first-week-card.tsx');
  assert.doesNotMatch(card_, /useOverviewCard|useOneTimeTurn/);
  // Not shown while Darkbloom's setup is on screen, and only with fresh readings.
  assert.match(
    card_,
    /const wanted = active && connected && !settingUp && !hidden;/,
  );
  // The hours count only once the collector has read the ruler, as the Pulse chips do.
  assert.match(card_, /reading\?\.gemma != null \? reading\.hours : null/);
});

test('it reads the shared daily reading and sends nothing of its own', () => {
  const sources = [
    'lib/first-week.ts',
    'lib/first-week-store.ts',
    'components/dashboard/first-week-panel.tsx',
    'components/dashboard/first-week-card.tsx',
  ].map(read);
  for (const source of sources)
    assert.doesNotMatch(
      source,
      /\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket|countFeature|navigator\./,
    );
  const earnings = read('components/dashboard/daily-earnings.tsx');
  // One request for the scale and the counts: the hook asks the same single-flight reading.
  assert.equal(earnings.match(/fetch\('\/api\/earnings-daily/g)?.length, 2);
  const hook = earnings.slice(
    earnings.indexOf('export function useDailyCounts'),
  );
  assert.match(
    hook.slice(0, hook.indexOf('const dateLabel')),
    /refreshTiers\(\)/,
  );
  assert.match(
    earnings,
    /historyStart: value\.historyStart,\s*completeDays: value\.completeDays/,
  );
});
