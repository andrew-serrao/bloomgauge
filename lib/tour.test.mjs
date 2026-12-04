// The tour: its words (names the app really has, none of the phrases the
// audits banned, no em dashes), its example screens (every lit piece exists, nothing in them can
// be pressed), the calendar's tiers, the progress and welcome-card rules, the recommended step in
// a new Mac's setup (with Skip), and where the tour is wired in. No network, no app: the sheet
// itself is checked in a browser (the PR's screenshots).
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

const load = (file) => import(pathToFileURL(project + file).href);
const content = await load('lib/tour-content.ts');
const stateLib = await load('lib/tour-state.ts');
const example = await load('lib/tour-example.ts');
const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { LitPieces, TourExampleScreen } = await load(
  'components/dashboard/tour-screens.tsx',
);
const { TourHubRow, TourSetupStep } = await load(
  'components/dashboard/tour.tsx',
);

const {
  ALL_TOUR_CHAPTERS,
  TOUR_CHAPTERS,
  TOUR_HELD_OUT,
  TOUR_PIECES,
  TOUR_THIS_SCREEN,
  TOUR_TOTAL_STEPS,
  tourFullRoute,
  tourProof,
  tourScreenRoute,
  tourStepAt,
  tourText,
  tourThisScreen,
} = content;

const read = (file) => fs.readFileSync(new URL(file, root), 'utf8');
/** The steps the tour plays, and every step written (the held-out Control chapter too). */
const steps = TOUR_CHAPTERS.flatMap((chapter) => chapter.steps);
const allSteps = ALL_TOUR_CHAPTERS.flatMap((chapter) => chapter.steps);
/** Every string the tour shows a person: the content module and the card, row and menu words. */
const strings = (value) =>
  typeof value === 'string'
    ? [value]
    : value && typeof value === 'object'
      ? Object.values(value).flatMap(strings)
      : [];
const tourWords = [
  ...strings(ALL_TOUR_CHAPTERS),
  ...strings({ ...tourText, rowProgress: tourText.rowProgress(2, 3) }),
];

test('four chapters written, in the order the design mock was approved, and all four played', () => {
  // 1.62: Earnings walks the Full home (Now with its ¢/h gauge, Totals, What pays now with its
  // load, Your earning days); tokens per hour left it for Analysis › Activity (Andrew's pick).
  assert.deepEqual(
    ALL_TOUR_CHAPTERS.map((chapter) => [chapter.name, chapter.steps.length]),
    [
      ['Earnings', 7],
      ['Control', 8],
      ['Analysis', 5],
      ['Make it pay', 1],
    ],
  );
  assert.equal(allSteps.length, 21);
  // The Control chapter was redrawn for Control › Now as it is (Oct 21): nothing is held out.
  assert.deepEqual(TOUR_HELD_OUT, []);
  assert.deepEqual(
    TOUR_CHAPTERS.map((chapter) => [chapter.name, chapter.steps.length]),
    [
      ['Earnings', 7],
      ['Control', 8],
      ['Analysis', 5],
      ['Make it pay', 1],
    ],
  );
  assert.equal(TOUR_TOTAL_STEPS, 21);
  assert.equal(tourFullRoute().length, 21);
  assert.equal(new Set(allSteps.map((step) => step.id)).size, allSteps.length);
  assert.equal(
    new Set(ALL_TOUR_CHAPTERS.map((c) => c.id)).size,
    ALL_TOUR_CHAPTERS.length,
  );
  // Only the order is filtered: every played chapter is one of the written ones, unchanged.
  for (const chapter of TOUR_CHAPTERS)
    assert.ok(ALL_TOUR_CHAPTERS.includes(chapter), chapter.id);
});

test('every step has a title, a "Use it when" and something to light up', () => {
  for (const step of allSteps) {
    assert.ok(step.title.length > 3, step.id);
    assert.ok(step.use.length > 10, step.id);
    assert.ok(step.what || step.list, `${step.id} says nothing`);
    if (step.focus !== 'cards') {
      assert.ok(step.focus.length > 0, step.id);
      for (const piece of step.focus)
        assert.ok(TOUR_PIECES.includes(piece), `${step.id}: ${piece}`);
    }
  }
  // Only the first step outlines every card.
  assert.deepEqual(
    allSteps.filter((step) => step.focus === 'cards').map((step) => step.id),
    ['cards'],
  );
});

test('the words never use an em dash and never say what the audits banned', () => {
  for (const text of tourWords) {
    assert.doesNotMatch(text, /—/, text);
    // The rating starts on day 9 (7 complete days; the install day never completes).
    assert.doesNotMatch(
      text,
      /ratings? (?:start |come |arrive )?after 7 days/i,
      text,
    );
    // A new Mac's Manager runs Recommended, which moves only on a clear, lasting lead.
    assert.doesNotMatch(text, /(?:picks|chooses) the best model/i, text);
    assert.doesNotMatch(text, /2[- ]minute tour/i, text);
    assert.doesNotMatch(text, /lorem|TODO|TBD/i, text);
  }
  // The two lines that carry the day-9 and switching-off facts are there (pass 2: the day
  // ratings are the earning days' colours).
  const earnings = ALL_TOUR_CHAPTERS[0].steps.find(
    (step) => step.id === 'days',
  );
  assert.match(earnings.newMac, /after 7 complete days/);
  const modes = ALL_TOUR_CHAPTERS[1].steps.find((step) => step.id === 'modes');
  assert.match(modes.newMac, /starts on Manager, running Recommended/);
});

test('names the tour uses for controls and views are names the app has', () => {
  const app = [
    ...fs
      .readdirSync(new URL('components/dashboard/', root))
      .map((f) =>
        f.startsWith('tour') ? '' : read('components/dashboard/' + f),
      ),
    ...fs
      .readdirSync(new URL('lib/', root))
      .map((f) =>
        /\.(ts|tsx)$/.test(f) && !f.startsWith('tour') && !f.includes('.test.')
          ? read('lib/' + f)
          : '',
      ),
  ].join('\n');
  // The words in the content module, and the names drawn on the example screens.
  const all = [
    ...tourWords,
    read('components/dashboard/tour-screens.tsx'),
  ].join('\n');
  // Pass 2: the decision log is "Manager history"; Edit layout stays for 1.62 (Andrew).
  const names = [
    'Edit layout',
    'What pays now',
    'Compare models',
    'Test my Mac',
    'Restart Darkbloom',
    'Restart BloomGauge',
    'Best model',
    'Best model at each load',
    'Macs like yours',
    'End trial',
    'Stop Darkbloom',
    'Models held at once',
    'Manager history',
    'Keep this Mac earning',
    'Custom rules',
    'Why this amount',
    'Manager Switching Rules',
  ];
  for (const name of names) {
    assert.ok(all.includes(name), `the tour should still mention "${name}"`);
    assert.ok(app.includes(name), `"${name}" is not in the app any more`);
  }
  // No step names a build number, the retired controls card or the retired evidence switch.
  const played = strings(TOUR_CHAPTERS).join('\n');
  assert.doesNotMatch(played, /controls card|controls mock|1\.62|evidence switch/i);
  assert.doesNotMatch(
    Object.values(tourText)
      .filter((v) => typeof v === 'string')
      .join('\n'),
    /controls card|1\.62|test build/i,
  );
  // No chapter carries a "test build" note any more.
  for (const chapter of ALL_TOUR_CHAPTERS)
    assert.equal('buildNote' in chapter, false, chapter.id);
});

test('1.63: the tour draws the one Analysis page: the models, the best model at each load, a model page', () => {
  const screens = read('components/dashboard/tour-screens.tsx');
  const pieces = (which) =>
    renderToStaticMarkup(
      React.createElement(
        LitPieces,
        { value: [] },
        React.createElement(TourExampleScreen, {
          example: { kind: 'analysis', which },
          today: new Date(2026, 9, 16, 12),
        }),
      ),
    );
  assert.match(pieces('models'), /data-t="a-models"/);
  assert.match(pieces('table'), /data-t="a-table"/);
  assert.match(pieces('views'), /data-t="a-views"/);
  // Analysis › Network and Activity are drawn too (Oct 21), each with the words the app's cards use.
  assert.match(pieces('network'), /data-t="a-network"/);
  assert.match(pieces('network'), /Network now/);
  assert.match(pieces('network'), /Network demand/);
  assert.match(pieces('activity'), /data-t="a-activity"/);
  assert.match(pieces('activity'), /Is demand reaching your Mac\?/);
  // The model page shows the same three tiles the app's model page does.
  const tiles = read('components/dashboard/analysis-model.tsx');
  for (const name of ['Load now', 'Pays now', 'You']) {
    assert.match(pieces('views'), new RegExp(`>${name}<`), name);
    assert.match(tiles, new RegExp(`<dt>${name}</dt>`), name);
  }
  // Control > Demand is gone, and so are its drawings.
  assert.doesNotMatch(screens, /DemandExample|kind: 'demand'/);
  assert.doesNotMatch(
    [...tourWords, screens].join('\n'),
    /Compare by load/,
    'the 1.61 view name is gone from what the tour says and draws',
  );
});

test('a build without the Guardian parts never names them', () => {
  const guardianNames = /Keep this Mac earning|Why not earning|Reliability/;
  for (const step of allSteps) {
    const text = tourProof(step, false) ?? '';
    assert.doesNotMatch(text, guardianNames, step.id);
    if (step.proofWithoutGuardian) {
      assert.match(tourProof(step, true), guardianNames, step.id);
      assert.equal(tourProof(step, false), step.proofWithoutGuardian);
    }
  }
  // Everything else is the same text in both builds.
  const plain = allSteps.filter((step) => !step.proofWithoutGuardian);
  for (const step of plain)
    assert.equal(tourProof(step, true), tourProof(step, false));
});

test('"Tour this screen" plays the steps about that screen, and only where this build can', () => {
  assert.deepEqual(TOUR_THIS_SCREEN, ['overview', 'history']);
  assert.deepEqual(
    tourScreenRoute('overview').map((ref) => tourStepAt(ref).id),
    ['cards', 'dial', 'verdict', 'totals', 'pays', 'load', 'days'],
  );
  assert.deepEqual(
    tourScreenRoute('history').map((ref) => tourStepAt(ref).id),
    ['models', 'compare', 'views'],
  );
  // Control, Network and Activity have steps, but only Overview has the menu item that plays one
  // screen, so they are not offered (TOUR_THIS_SCREEN).
  assert.deepEqual(
    tourScreenRoute('now').map((ref) => tourStepAt(ref).id),
    ['status', 'modes', 'pick', 'switch', 'buttons', 'lights', 'more'],
  );
  assert.deepEqual(
    tourScreenRoute('rule').map((ref) => tourStepAt(ref).id),
    ['rules'],
  );
  assert.equal(tourScreenRoute('network').length, 1);
  assert.equal(tourScreenRoute('activity').length, 1);
  for (const screen of ['overview', 'history'])
    assert.equal(tourThisScreen(screen), true, screen);
  for (const screen of ['now', 'rule', 'demand', 'machines', 'help', 'tools', 'charts'])
    assert.equal(tourThisScreen(screen), false, screen);
  // The habits belong to no screen; the other 20 steps do.
  assert.deepEqual(
    steps.filter((step) => step.screen === null).map((step) => step.id),
    ['habits'],
  );
  assert.equal(steps.filter((step) => step.screen !== null).length, 20);
});

// --- the example screens -----------------------------------------------------------------
const draw = (exampleKind, lit = []) =>
  renderToStaticMarkup(
    React.createElement(
      LitPieces,
      { value: lit },
      React.createElement(TourExampleScreen, {
        example: exampleKind,
        today: new Date(2026, 9, 16, 12),
      }),
    ),
  );

test('each step draws its screen, with the lit pieces on it', () => {
  for (const step of allSteps) {
    const lit = step.focus === 'cards' ? [] : step.focus;
    const html = draw(step.example, lit);
    assert.ok(html.length > 200, step.id);
    for (const piece of lit) {
      // The tag that carries the piece's id also carries the lit class.
      const tag = html.match(new RegExp(`<[^>]*data-t="${piece}"[^>]*>`));
      assert.ok(tag, `${step.id}: ${piece} is not drawn`);
      assert.match(
        tag[0],
        /class="[^"]*\bon\b/,
        `${step.id}: ${piece} is not drawn lit`,
      );
    }
  }
});

test('a piece that is not lit is drawn without the lit class', () => {
  const html = draw({ kind: 'overview' }, ['verdict']);
  assert.match(html, /data-t="verdict" class="tx-wordrow on"/);
  assert.doesNotMatch(html, /data-t="dial" class="tx-dialbox on"/);
});

test('the drawings are pictures: nothing in them can be pressed, followed or typed in', () => {
  const kinds = [
    { kind: 'overview' },
    { kind: 'control', switchText: 'x', pick: 'Qwen 3.8 27B', lights: true },
    { kind: 'control' },
    { kind: 'rules' },
    { kind: 'more' },
    { kind: 'analysis', which: 'models' },
    { kind: 'analysis', which: 'table' },
    { kind: 'analysis', which: 'views' },
    { kind: 'habits' },
  ];
  for (const kind of kinds) {
    const html = draw(kind);
    assert.doesNotMatch(
      html,
      /<(button|a|input|select|textarea|form)[\s>]/i,
      JSON.stringify(kind),
    );
    assert.doesNotMatch(
      html,
      /\bhref=|\bonclick=|tabindex/i,
      JSON.stringify(kind),
    );
    assert.doesNotMatch(html, /—/);
  }
});

test('every piece a step lights is drawn by the example it names', () => {
  // The same check from the other side: no piece id in the list goes unused.
  const used = new Set(
    allSteps.flatMap((step) => (step.focus === 'cards' ? [] : step.focus)),
  );
  for (const piece of TOUR_PIECES)
    assert.ok(used.has(piece), `${piece} is never lit`);
});

test('the home example reads like the real cards: the status line, Totals, Your Macs, Now, What pays now, the days, then Reliability', () => {
  const html = draw({ kind: 'overview' });
  const at = (text) => {
    assert.ok(html.includes(text), text);
    return html.indexOf(text);
  };
  // The phone's order (home-glance.tsx, 1.62): the status line, Totals, Your Macs, then the
  // layout: Now (the word before the cents' usual line), What pays now with the load and Your
  // earning days.
  assert.ok(at('All good') < at('Totals'));
  assert.ok(at('Totals') < at('Your Macs'));
  assert.ok(at('Your Macs') < at('8.40¢'));
  assert.ok(at('8.40¢') < at('Good'));
  assert.ok(at('Good') < at('2.3× usual for 5 PM'));
  assert.ok(at('2.3× usual for 5 PM') < at('pays best now'));
  assert.ok(at('pays best now') < at('Load 0.41 · 1.2× usual'));
  assert.ok(at('Load 0.41 · 1.2× usual') < at('Expected pay by model'));
  assert.ok(at('Expected pay by model') < at('Your earning days'));
  for (const label of ['Today', 'Last 7 days', 'Balance', 'Earned in total'])
    assert.match(html, new RegExp(`>${label}<`), label);
  // Model demand's bars are gone from the home, and since Andrew's pick for 1.62 so is the
  // tokens gauge (Analysis › Activity).
  assert.doesNotMatch(html, /Model demand|tokens \/ hour/);
  // Reliability is last on a phone, and only in a build that has it.
  assert.doesNotMatch(html, /Reliability/);
  const guardian = renderToStaticMarkup(
    React.createElement(
      LitPieces,
      { value: [] },
      React.createElement(TourExampleScreen, {
        example: { kind: 'overview' },
        today: new Date(2026, 9, 16, 12),
        guardian: true,
      }),
    ),
  );
  assert.ok(
    guardian.indexOf('Your earning days') < guardian.indexOf('Reliability'),
  );
  // The days read in the zone words, green or neutral: no steady, outstanding, purple or gold.
  const days = html.slice(html.indexOf('Your earning days'));
  for (const word of ['Quiet', 'Fair', 'Good', 'Great'])
    assert.match(days, new RegExp(`${word}: `), word);
  assert.doesNotMatch(days, /steady|outstanding|t-great|t-gold|purple/i);
  assert.match(days, /class="tx-cell z-great/);
});

test('the control example shows three modes and the Switch bar only when a switch is asked for', () => {
  const resting = draw({ kind: 'control' });
  assert.match(resting, /Manual/);
  assert.match(resting, /Manager/);
  assert.match(resting, /Autopilot/);
  assert.match(resting, /Restart BloomGauge/);
  assert.doesNotMatch(resting, /data-t="switch"/);
  const switching = draw({
    kind: 'control',
    switchText: 'Try Qwen 3.8 27B now. Back to Gemma 4 26B after.',
    pick: 'Qwen 3.8 27B',
  });
  assert.match(switching, /data-t="switch"/);
  // The Mac buttons sit above the mode card whatever is asked (Control › Now's order).
  assert.match(switching, /data-t="buttons"/);
  assert.match(switching, />Confirm</);
  assert.match(switching, /Try Qwen 3\.8 27B now/);
  // The one status is drawn at the top, with its words.
  assert.match(resting, /data-t="status"/);
  assert.match(resting, /Working on a request/);
  // Six lights; the one with nothing to show yet has no state class.
  assert.equal(
    draw({ kind: 'control', lights: true }).match(/class="led[ "]/g).length,
    6,
  );
});

// --- the calendar --------------------------------------------------------------------------
test('the example calendar is a month that ends today, with the real tier rules', () => {
  const today = new Date(2026, 9, 16, 12); // Friday
  const calendar = example.exampleCalendar(today);
  assert.equal(calendar.days.length, 30);
  assert.equal(calendar.days.at(-1).today, true);
  assert.equal(calendar.days.at(-1).tier, null);
  assert.equal(calendar.days.at(-1).amount, example.EXAMPLE_TODAY_AMOUNT);
  assert.equal(calendar.days.filter((day) => day.today).length, 1);
  // 29 complete days before today; the first label names its month, and so does every 1st.
  assert.equal(calendar.days[0].label, 'Sep 17');
  assert.equal(
    calendar.days.find((day) => day.label.startsWith('Oct 1')).label,
    'Oct 1',
  );
  // Weeks start on Monday: Sep 17 2026 is a Thursday, so three blanks come first.
  assert.equal(calendar.offset, 3);
  // Tiers follow the 25th/50th/75th/90th percentile of the complete days, lowest to highest.
  const rank = { quiet: 0, steady: 1, good: 2, great: 3, outstanding: 4 };
  const complete = calendar.days.slice(0, 29);
  for (const a of complete)
    for (const b of complete)
      if (a.amount < b.amount) assert.ok(rank[a.tier] <= rank[b.tier]);
  for (const tier of example.EXAMPLE_TIERS)
    assert.ok(
      complete.some((day) => day.tier === tier),
      `no ${tier} day`,
    );
  assert.equal(calendar.legend.length, 5);
  assert.match(calendar.legend[0].text, /^Under \$/);
  assert.match(calendar.legend[4].text, /\+ outstanding$/);
  assert.match(
    calendar.summary,
    /recorded in range · 29 complete days · \$[\d.]+ \/ day average/,
  );
  // Thresholds rise.
  const thresholds = calendar.legend.map((item) =>
    Number(item.text.match(/\$([\d.]+)/)[1]),
  );
  assert.deepEqual(
    [...thresholds].sort((a, b) => a - b),
    thresholds,
  );
});

test('the calendar needs no clock: the same day always draws the same month', () => {
  const a = example.exampleCalendar(new Date(2027, 0, 5, 3));
  const b = example.exampleCalendar(new Date(2027, 0, 5, 23));
  assert.deepEqual(a, b);
  assert.equal(a.days[0].label, 'Dec 7');
});

// --- progress and the welcome card ----------------------------------------------------------
test('the saved progress round-trips and damage reads as a new person', () => {
  const chapters = ALL_TOUR_CHAPTERS.map((chapter) => chapter.id);
  const state = {
    done: ['demand-analysis', 'earnings'],
    welcome: 'later',
    laterUntil: 12345,
  };
  const back = stateLib.readTourState(stateLib.writeTourState(state), chapters);
  assert.deepEqual(back, state);
  const fresh = stateLib.freshTourState();
  for (const raw of [
    null,
    '',
    'nope',
    '[]',
    // The test builds kept chapter numbers: they read as a new person too.
    '{"done":[0,1],"welcome":"started","laterUntil":0}',
    '{"done":["earnings",1],"welcome":"new","laterUntil":0}',
    '{"done":[],"welcome":"later","laterUntil":"x"}',
    '{"done":[],"welcome":"gone","laterUntil":0}',
    '{"done":"earnings","welcome":"new","laterUntil":0}',
  ])
    assert.deepEqual(stateLib.readTourState(raw, chapters), fresh, String(raw));
  // A repeat counts once; an id that is not a chapter (one that left the tour) is forgotten,
  // and the rest of the saved answer stays.
  assert.deepEqual(
    stateLib.readTourState(
      '{"done":["control","control","gone","earnings"],"welcome":"started","laterUntil":0}',
      chapters,
    ),
    { done: ['control', 'earnings'], welcome: 'started', laterUntil: 0 },
  );
});

test('the welcome card shows until the tour is opened; Later hides it for a day', () => {
  const now = 1_000_000;
  let state = stateLib.freshTourState();
  assert.equal(stateLib.welcomeWanted(state, now), true);
  state = stateLib.withWelcomeLater(state, now);
  assert.equal(state.welcome, 'later');
  assert.equal(stateLib.welcomeWanted(state, now), false);
  assert.equal(
    stateLib.welcomeWanted(state, now + stateLib.TOUR_LATER_MS - 1),
    false,
  );
  assert.equal(
    stateLib.welcomeWanted(state, now + stateLib.TOUR_LATER_MS),
    true,
  );
  assert.equal(stateLib.TOUR_LATER_MS, 24 * 60 * 60 * 1000);
  state = stateLib.withTourStarted(state);
  assert.equal(state.welcome, 'started');
  assert.equal(
    stateLib.welcomeWanted(state, now + 10 * stateLib.TOUR_LATER_MS),
    false,
  );
  // Starting twice changes nothing (the same object, so nothing is saved again).
  assert.equal(stateLib.withTourStarted(state), state);
});

test('a chapter counts once, by its id', () => {
  let state = stateLib.freshTourState();
  state = stateLib.withChapterDone(state, 'make-it-pay');
  state = stateLib.withChapterDone(state, 'earnings');
  assert.deepEqual(state.done, ['make-it-pay', 'earnings']);
  assert.equal(stateLib.withChapterDone(state, 'earnings'), state);
});

test('progress is by id, so a chapter joining later shifts no one', () => {
  // What a person who finished the Oct 16 chapters saved (Control was held out then) ...
  const saved = stateLib.writeTourState({
    done: ['earnings', 'demand-analysis', 'make-it-pay'],
    welcome: 'started',
    laterUntil: 0,
  });
  // ... still means the same chapters now Control is played: it is not counted as done.
  const later = stateLib.readTourState(
    saved,
    ALL_TOUR_CHAPTERS.map((chapter) => chapter.id),
  );
  assert.deepEqual(later.done, ['earnings', 'demand-analysis', 'make-it-pay']);
  assert.ok(!later.done.includes('control'));
});

// --- the store (this browser's copy and the request to open) ---------------------------------
test('opening the tour records it, closing it clears the request, reset starts over', async () => {
  const saved = new Map();
  globalThis.localStorage = {
    getItem: (key) => (saved.has(key) ? saved.get(key) : null),
    setItem: (key, value) => saved.set(key, String(value)),
  };
  const store = await load('lib/tour-store.ts');
  assert.equal(store.getTourRequest(), null);
  assert.equal(store.getTourState().welcome, 'new');

  store.openTour();
  const full = store.getTourRequest();
  assert.equal(full.route.length, 21);
  assert.equal(full.screenOnly, false);
  assert.equal(full.at, 0);
  assert.equal(store.getTourState().welcome, 'started');
  assert.match(saved.get(stateLib.TOUR_STATE_KEY), /"welcome":"started"/);

  store.openTour({ chapter: 2 });
  const third = store.getTourRequest();
  assert.notEqual(third.id, full.id);
  assert.deepEqual(third.route[third.at], { chapter: 2, step: 0 });

  store.openTour({ screen: 'history' });
  const analysis = store.getTourRequest();
  assert.equal(analysis.screenOnly, true);
  assert.equal(analysis.route.length, 3);
  assert.equal(analysis.at, 0);

  const before = store.getTourRequest();
  store.openTour({ screen: 'no-such-screen' }); // nothing to play: nothing happens
  assert.equal(store.getTourRequest(), before);

  store.finishTourChapter('demand-analysis');
  store.finishTourChapter('demand-analysis');
  assert.deepEqual(store.getTourState().done, ['demand-analysis']);
  assert.match(
    saved.get(stateLib.TOUR_STATE_KEY),
    /"done":\["demand-analysis"\]/,
  );

  store.closeTour();
  assert.equal(store.getTourRequest(), null);

  store.resetTour();
  assert.deepEqual(store.getTourState(), stateLib.freshTourState());
  assert.equal(stateLib.welcomeWanted(store.getTourState(), Date.now()), true);

  store.hideTourWelcome();
  assert.equal(store.getTourState().welcome, 'later');
  assert.equal(stateLib.welcomeWanted(store.getTourState(), Date.now()), false);
  delete globalThis.localStorage;
});

test('blocked storage still works for this visit', async () => {
  globalThis.localStorage = {
    getItem() {
      throw new Error('SecurityError');
    },
    setItem() {
      throw new Error('QuotaExceededError');
    },
  };
  const store = await load('lib/tour-store.ts');
  store.resetTour();
  store.finishTourChapter('make-it-pay');
  assert.deepEqual(store.getTourState().done, ['make-it-pay']);
  delete globalThis.localStorage;
});

// --- the recommended step in a new Mac's setup ----------------------------------------------
test('Skip on the setup step hides the welcome card for good; only an unanswered tour is asked', () => {
  const now = 5_000_000;
  const fresh = stateLib.freshTourState();
  assert.equal(stateLib.setupTourOffered(fresh), true);
  const skipped = stateLib.withTourSkipped(fresh);
  assert.equal(skipped.welcome, 'skipped');
  assert.equal(stateLib.welcomeWanted(skipped, now), false);
  assert.equal(
    stateLib.welcomeWanted(skipped, now + 400 * stateLib.TOUR_LATER_MS),
    false,
  );
  // Starting twice, skipping twice: the same object, so nothing is saved again.
  assert.equal(stateLib.withTourSkipped(skipped), skipped);
  // Opened, put off or skipped: not asked again in setup.
  for (const state of [
    stateLib.withTourStarted(fresh),
    stateLib.withWelcomeLater(fresh, now),
    skipped,
  ])
    assert.equal(stateLib.setupTourOffered(state), false, state.welcome);
  // It is kept, and opening the tour later from More still counts as started.
  assert.deepEqual(
    stateLib.readTourState(
      stateLib.writeTourState(skipped),
      ALL_TOUR_CHAPTERS.map((chapter) => chapter.id),
    ),
    skipped,
  );
  assert.equal(stateLib.withTourStarted(skipped).welcome, 'started');
});

test('Skip is kept in this browser and ends the setup question and the card together', async () => {
  const saved = new Map();
  globalThis.localStorage = {
    getItem: (key) => (saved.has(key) ? saved.get(key) : null),
    setItem: (key, value) => saved.set(key, String(value)),
  };
  const store = await load('lib/tour-store.ts');
  store.resetTour();
  assert.equal(stateLib.setupTourOffered(store.getTourState()), true);
  store.skipTourWelcome();
  assert.equal(store.getTourState().welcome, 'skipped');
  assert.match(saved.get(stateLib.TOUR_STATE_KEY), /"welcome":"skipped"/);
  assert.equal(stateLib.setupTourOffered(store.getTourState()), false);
  assert.equal(stateLib.welcomeWanted(store.getTourState(), Date.now()), false);
  // The tour stays reachable: opening it from More changes the answer to started.
  store.openTour();
  assert.equal(store.getTourState().welcome, 'started');
  store.closeTour();
  store.resetTour();
  delete globalThis.localStorage;
});

test('the setup step is asked while setup is open and nothing else is on screen', async () => {
  const store = await load('lib/tour-store.ts');
  const Probe = ({ active }) =>
    React.createElement('b', null, String(store.useSetupTourStep(active).show));
  // A new Mac (nothing saved) with setup open: asked. Closed, or behind step 0: not asked.
  assert.match(
    renderToStaticMarkup(React.createElement(Probe, { active: true })),
    /true/,
  );
  assert.match(
    renderToStaticMarkup(React.createElement(Probe, { active: false })),
    /false/,
  );
});

test('the setup step is a recommended tour with a real Skip button and the chapters it plays', () => {
  const html = renderToStaticMarkup(
    React.createElement(TourSetupStep, {
      guardian: true,
      onStart() {},
      onSkip() {},
    }),
  );
  assert.match(html, /<h1>Take a quick tour first\.<\/h1>/);
  assert.match(html, />Recommended</);
  // Skip comes first in the page and is a button, not a link; Start is the main button.
  const buttons = [
    ...html.matchAll(/<button([^>]*)>([\s\S]*?)<\/button>/g),
  ].map(([, attributes, inner]) => [
    inner.replace(/<[^>]*>/g, ''),
    attributes.includes('setup-primary'),
  ]);
  assert.deepEqual(buttons, [
    [tourText.setupSkip, false],
    [tourText.setupStart, true],
  ]);
  assert.doesNotMatch(html, /<a[\s>]/);
  assert.equal(TOUR_CHAPTERS.length, 4);
  assert.match(html, /aria-label="The chapters"/);
  assert.match(html, />Control</);
  for (const chapter of TOUR_CHAPTERS)
    assert.match(
      html,
      new RegExp(
        `<strong>${chapter.name}</strong><span>${tourText.steps(chapter.steps.length)}</span>`,
      ),
    );
  assert.match(
    html,
    new RegExp(`About ${content.TOUR_MINUTES} minutes in all`),
  );
  assert.match(html, /If you skip it, it stays under More → Tour\./);
});

test("the minutes it promises come from the tour's own words, not from a guess", () => {
  const words = (text) => (text ? text.split(/\s+/).filter(Boolean).length : 0);
  const readAll = steps.reduce(
    (sum, step) =>
      sum +
      words(step.title) +
      words(step.what) +
      (step.list ?? []).reduce((n, item) => n + words(item), 0) +
      words(step.use) +
      words(step.newMac),
    0,
  );
  assert.equal(content.tourWordCount(), readAll);
  // The closed "How it works" rows are not counted: they are not read unless opened.
  const proofs = steps.reduce((sum, step) => sum + words(step.proof), 0);
  assert.ok(proofs > 0 && content.tourWordCount() < readAll + proofs);
  assert.equal(
    content.TOUR_MINUTES,
    Math.max(1, Math.round(readAll / 225 + (TOUR_TOTAL_STEPS * 8) / 60)),
  );
  // 12 short steps take minutes, not seconds and not an hour.
  assert.ok(content.TOUR_MINUTES >= 3 && content.TOUR_MINUTES <= 12);
  assert.equal(
    tourText.setupTime,
    `About ${content.TOUR_MINUTES} minutes in all. Stop any time.`,
  );
  // "More → Tour" is the real place: the More hub's row is called Tour.
  assert.ok(tourText.setupNote.includes(`More → ${tourText.title}`));
});

test('the words about the tour follow the chapters it plays and carry no test-build leftovers', () => {
  assert.equal(
    tourText.rowDetail,
    'Four short chapters on what each tile means.',
  );
  assert.match(
    tourText.cardBody,
    /^Four short chapters on what each tile means /,
  );
  // The Control chapter is played, so setup promises modes and buttons.
  assert.match(tourText.setupBody, /mode|button/i);
  assert.match(tourText.setupBody, /what every tile means/);
  // The More row says it too (a fresh visit has no progress to show).
  const row = renderToStaticMarkup(React.createElement(TourHubRow));
  assert.match(row, /Four short chapters on what each tile means\./);
  // The test build's note and "Reset tour" button are gone from the words and the sheet.
  assert.equal('reset' in tourText, false);
  const sheet = read('components/dashboard/tour.tsx');
  assert.doesNotMatch(sheet, /resetTour|buildNote|tour-reset|tour-build-note/);
  assert.doesNotMatch(
    read('components/dashboard/tour.css'),
    /tour-reset|tour-build-note/,
  );
});

test('first-launch asks after step 0 and before the flows, for every new Mac, and keeps it local', () => {
  const launch = read('components/dashboard/first-launch.tsx');
  // The hook runs on every render (before the early return that hands over to the dashboard),
  // and step 0 is worked out before it.
  const step0 = launch.indexOf('const step0 = ');
  const hook = launch.indexOf('useSetupTourStep(setupOpen && !step0)');
  // (1.62: it hands over once the phone step, the last one, is over too.)
  const handOver = launch.indexOf(
    'if (data?.completed && !phoneAfter) return <>{children}</>;',
  );
  assert.ok(step0 > 0 && step0 < hook && hook < handOver);
  assert.equal(
    launch.split('const step0 = ').length,
    2,
    'step 0 is defined once',
  );
  // On screen: step 0, then the tour step, then the chooser and the three flows.
  const stepZero = launch.indexOf(') : step0 ? (');
  const tour = launch.indexOf(') : tourStep.show ? (');
  const chooser = launch.indexOf(') : flow === null ? (');
  assert.ok(stepZero > 0 && stepZero < tour && tour < chooser);
  assert.match(
    launch.slice(tour, chooser),
    /<TourSetupStep\s+guardian=\{GuardianWhy !== null\}\s+onStart=\{tourStep\.start\}\s+onSkip=\{tourStep\.skip\}\s+\/>/,
  );
  // No flow is left out (existing Darkbloom, the chooser's new, a viewer), and nothing is counted
  // or sent for it: the answer stays in this browser with the progress.
  assert.match(launch, /\) : tourStep\.show \? \(\n\s+<TourSetupStep/);
  assert.doesNotMatch(launch, /countPress\([^)]*tour|sendCounts\([^)]*tour/i);
  // Existing users keep the welcome card: it is still on Overview, and setup is closed for them.
  assert.match(read('app/page.tsx'), /<TourWelcomeCard/);
});

// --- where the tour is wired in -----------------------------------------------------------
test('the More hub lists Tour between Help and Settings', () => {
  const nav = read('components/dashboard/app-navigation.tsx');
  const help = nav.indexOf(
    "'Report a problem, troubleshooting, the Guide and About.'",
  );
  const tour = nav.indexOf('[tourRow, tourText.title, tourText.rowDetail]');
  const settings = nav.indexOf(
    "'Phone access, appearance, layout and privacy.'",
  );
  assert.ok(help > 0 && help < tour && tour < settings);
  // Add another Mac left the hub (Oct 30 pass): All Macs has it.
  assert.doesNotMatch(nav, /addAnotherMac/);
  // The Tour row opens the sheet itself; the other rows keep their one handler.
  assert.match(nav, /id === tourRow \? \(\s*<TourHubRow key=\{id\} \/>/);
  assert.match(nav, /row\[0\] === tourRow/);
});

test('Overview has the welcome card above the cards and "Tour this screen" in the ⋯ menu', () => {
  const page = read('app/page.tsx');
  const overview = page.slice(page.indexOf('<AppScreen name="overview">'));
  const card = overview.indexOf('<TourWelcomeCard');
  const grid = overview.indexOf('<EarningsLayout');
  assert.ok(card > 0 && card < grid);
  assert.match(
    overview.slice(card, grid),
    /active=\{navigation\.screen === 'overview' && !paused\}\s*waiting=\{setupCard\.card !== null\}/,
  );
  assert.match(page, /<TourSheet guardian=\{GuardianWhy !== null\} \/>/);
  // Redesign pass 2: no "Tour this screen" on the device line; Overview's ⋯ menu offers it.
  assert.doesNotMatch(page, /TourThisScreenLink|tourThisScreen/);
  assert.match(
    page,
    // 1.62 polish: nor on More's hub, Settings and Help.
    /\{!\['machines', 'overview', 'tools', 'settings', 'help'\]\.includes\(\s*navigation\.screen,\s*\) && \(\s*<div className="device-scope"/,
  );
  const layout = read('components/dashboard/earnings-layout.tsx');
  assert.match(layout, /<TourMenuItem\s+screen="overview"/);
});

test('the tour reads and sends nothing: no network, no Mac, no counting', () => {
  for (const file of [
    'lib/tour-content.ts',
    'lib/tour-state.ts',
    'lib/tour-store.ts',
    'lib/tour-example.ts',
    'components/dashboard/tour.tsx',
    'components/dashboard/tour-screens.tsx',
  ]) {
    const source = read(file);
    assert.doesNotMatch(
      source,
      /fetch\(|XMLHttpRequest|sendBeacon|WebSocket/,
      file,
    );
    assert.doesNotMatch(
      source,
      /countFeature|countScreen|startFeatureTask/,
      file,
    );
    assert.doesNotMatch(source, /sessionStorage|document\.cookie/, file);
  }
  // Browser storage is used in one place, and only for the progress (comments may name it).
  const code = (file) =>
    read(file)
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '');
  assert.deepEqual(
    [
      'lib/tour-content.ts',
      'lib/tour-state.ts',
      'lib/tour-example.ts',
      'components/dashboard/tour.tsx',
    ].filter((file) => /localStorage/.test(code(file))),
    [],
  );
  assert.match(
    read('lib/tour-store.ts'),
    /localStorage\.getItem\(TOUR_STATE_KEY\)/,
  );
});

test('the stylesheet uses the theme tokens and no literal colours', () => {
  const css = read('components/dashboard/tour.css');
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, '');
  assert.doesNotMatch(bare, /#[0-9a-fA-F]{3,8}\b/, 'a literal hex colour');
  assert.doesNotMatch(
    bare,
    /\b(?:rgb|rgba|hsl|hsla|oklch)\(/,
    'a literal colour function',
  );
  // Every palette token it names exists in both themes.
  const palette = read('app/theme-palette.css');
  for (const token of new Set(bare.match(/--c-[0-9a-f]+/g) ?? [])) {
    const defined = palette.match(new RegExp(`^  ${token}:`, 'gm')) ?? [];
    assert.ok(defined.length >= 2, `${token} is not defined for both themes`);
  }
  // The tour sheet is a dialog: the sheet's own rule overrides the default narrow width.
  assert.match(
    css,
    /\.tour-sheet\[data-slot='dialog-content'\] \{[^}]*max-width: none;/,
  );
});
